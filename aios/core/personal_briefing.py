"""Proactive secretary: day briefing, evening wrap, due reminders.

Built against the ``aios.core.schedule_service`` contract (async, db-first).
That service is built concurrently, so it is resolved lazily through
``sys.modules``/import at call time — never at import time — and every
service result is read through dict-or-object accessors, because the
contract allows either task dicts or ``PersonalTask`` rows.

Quiet hours: ``aios/core/routine_quiet.py`` only defines silent-result
tokens and ``aios/core/workday.py`` is an agent board; neither exposes an
``is_quiet(org, now)`` helper. So the local window below is used instead:
23:00–07:00 in the briefing timezone suppresses non-blocker reminders
(morning/evening briefings are time-gated by the cron tick itself).

Reminders are org-scoped (``due_reminders`` takes org only). Org-wide
tasks (``owner_user_id == ""``) therefore land in the one combined owner
message; with several owners the text carries no per-owner routing.
"""

import logging
import sys
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from aios.core.owner_notify import deliver_owner

logger = logging.getLogger(__name__)

_WEEKDAYS_PT = (
    "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
    "sexta-feira", "sábado", "domingo",
)
_QUIET_START_HOUR = 23
_QUIET_END_HOUR = 7
_OVERDUE_SHOW = 10


def _schedule_service():
    """Resolve schedule_service lazily (concurrent build; tests inject a fake)."""
    mod = sys.modules.get("aios.core.schedule_service")
    if mod is not None:
        return mod
    import aios.core.schedule_service as svc

    return svc


def _get(obj, name, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _tz(tz_name: str):
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("America/Sao_Paulo")


def _parse_dt(value):
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _local(value, tz):
    """Localize for display: naive datetimes are UTC (repo DB convention)."""
    dt = _parse_dt(value)
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def _utc_naive(value, now=None):
    dt = _parse_dt(value) if value is not None else (now or datetime.now(timezone.utc))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).replace(tzinfo=None)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _resolve_now(now, tz_name: str) -> datetime:
    local = _local(now, _tz(tz_name)) if now is not None else datetime.now(_tz(tz_name))
    return local


def is_quiet(now=None, tz_name: str = "America/Sao_Paulo") -> bool:
    """23:00–07:00 local window. No blocker bypass: reminders are non-blocker."""
    local = _resolve_now(now, tz_name)
    return local.hour >= _QUIET_START_HOUR or local.hour < _QUIET_END_HOUR


def _hm(value, tz) -> str:
    local = _local(value, tz)
    return local.strftime("%H:%M") if local else "??:??"


def _range(start, end, tz) -> str:
    s = _hm(start, tz)
    if end is None:
        return s
    return f"{s}–{_hm(end, tz)}"


def _short(text, limit: int = 80) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _day_bounds(day: date, tz):
    start = datetime.combine(day, time.min, tzinfo=tz)
    return start, start + timedelta(days=1)


def _header(prefix: str, day: date) -> str:
    return f"{prefix} — {_WEEKDAYS_PT[day.weekday()]}, {day.strftime('%d/%m/%Y')}"


def _item_range(obj, tz, start_names=("start_at", "start", "block_start"), end_names=("end_at", "end", "block_end")):
    start = next((v for n in start_names if (v := _get(obj, n)) is not None), None)
    end = next((v for n in end_names if (v := _get(obj, n)) is not None), None)
    return _range(start, end, tz)


def _event_line(ev, tz) -> str:
    title = _short(_get(ev, "title") or _get(ev, "kind") or "evento")
    line = f"{_item_range(ev, tz)} {title}"
    extra = _get(ev, "location") or _get(ev, "meeting_url")
    if extra:
        line += f" ({_short(extra, 40)})"
    return line


def _task_line(task, tz) -> str:
    title = _short(_get(task, "title") or "tarefa")
    due = _local(_get(task, "due_at"), tz)
    when = due.strftime("%d/%m %H:%M") if due else ""
    prio = _get(task, "priority")
    # Real PersonalTask.priority is an int (default 3) with no stated scale;
    # only surface legacy string priorities, never a bare int.
    prio_label = f"[{prio}]" if isinstance(prio, str) and prio and prio != "normal" else ""
    bits = [b for b in (when, prio_label) if b]
    return f"- {title}" + (f" ({' '.join(bits)})" if bits else "")


def _request_line(req, tz) -> str:
    label = _get(req, "reason") or _get(req, "decision_needed") or "pedido de agenda"
    proposed = _get(req, "proposed_start")
    when = _local(proposed, tz)
    bits = []
    if when:
        bits.append(when.strftime("%d/%m %H:%M"))
    dur = _get(req, "duration_min")
    if dur:
        bits.append(f"{dur}min")
    urgency = _get(req, "urgency")
    if urgency and urgency != "normal":
        bits.append(str(urgency))
    return f"- {_short(label)}" + (f" ({', '.join(bits)})" if bits else "")


def format_reminder(item, when_label: str = "", tz_name: str = "America/Sao_Paulo") -> str:
    """One-line PT reminder for a calendar event or a personal task."""
    tz = _tz(tz_name)
    title = _short(_get(item, "title") or _get(item, "reason") or "lembrete")
    if _get(item, "due_at") is not None:
        due = _get(item, "due_at")
        bits = [f"prazo {_hm(due, tz)}" if due else "", when_label]
        suffix = " ".join(b for b in bits if b)
        return f"Lembrete de tarefa: {title}" + (f" ({suffix})" if suffix else "")
    start = _get(item, "start_at") or _get(item, "remind_at")
    bits = [f"às {_hm(start, tz)}" if start else "", when_label]
    suffix = " ".join(b for b in bits if b)
    text = f"Lembrete: {title}" + (f" ({suffix})" if suffix else "")
    extra = _get(item, "meeting_url") or _get(item, "location")
    if extra:
        text += f" — {_short(extra, 60)}"
    return text


async def _pending_hitl_count(db, org_id) -> int | None:
    if db is None:
        return None
    try:
        from aios.db.models import PendingAction

        row = (
            await db.execute(
                select(func.count(PendingAction.id)).where(
                    PendingAction.org_id == org_id,
                    PendingAction.status == "pending",
                )
            )
        ).scalar()
        return int(row or 0)
    except Exception:
        logger.debug("pending HITL count unavailable org=%s", org_id, exc_info=True)
        try:
            await db.rollback()
        except Exception:
            pass
        return None


async def _overdue_tasks(db, org_id, owner_user_id, day: date, tz) -> list:
    svc = _schedule_service()
    day_start_local, _ = _day_bounds(day, tz)
    due_before = day_start_local.astimezone(timezone.utc).replace(tzinfo=None)
    try:
        rows = await svc.list_tasks(
            db, org_id, owner_user_id=owner_user_id, status="open",
            due_before=due_before, limit=1000,
        )
    except Exception:
        # schedule_service.list_tasks(due_before=...) currently raises
        # TypeError (conds.append(a, b) at schedule_service.py:588).
        # Fall back to an unfiltered listing; the python filter below applies.
        logger.warning("list_tasks due_before failed org=%s; retrying unfiltered", org_id, exc_info=True)
        try:
            rows = await svc.list_tasks(
                db, org_id, owner_user_id=owner_user_id, status="open", limit=1000,
            )
        except Exception:
            logger.exception("overdue list_tasks failed org=%s", org_id)
            return []
    overdue = []
    for t in rows or []:
        due = _local(_get(t, "due_at"), tz)
        if due is not None and due < day_start_local:
            overdue.append(t)
    overdue.sort(key=lambda t: _local(_get(t, "due_at"), tz) or day_start_local)
    return overdue


def _block_lines(task_blocks, tz) -> list[str]:
    lines = []
    for item in task_blocks or []:
        if isinstance(item, (tuple, list)) and len(item) == 3:
            obj, start, end = item
            lines.append(f"- {_range(start, end, tz)} {_short(_get(obj, 'title') or 'bloqueio')}")
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            start, end = item
            lines.append(f"- {_range(start, end, tz)} bloqueio")
        else:
            lines.append(f"- {_item_range(item, tz)} {_short(_get(item, 'title') or 'bloqueio')}")
    return lines


async def build_day_briefing(db, org_id, owner_user_id, day: date, *, tz_name: str = "America/Sao_Paulo") -> str:
    tz = _tz(tz_name)
    svc = _schedule_service()
    agenda = await svc.agenda_day(db, org_id, owner_user_id, day, tz_name=tz_name)
    day_start, day_end = _day_bounds(day, tz)

    events = sorted(
        agenda.get("events") or [],
        key=lambda e: _local(_get(e, "start_at") or _get(e, "start"), tz) or day_end,
    )
    overdue = await _overdue_tasks(db, org_id, owner_user_id, day, tz)
    overdue_ids = {_get(t, "id") for t in overdue if _get(t, "id")}

    tasks_today = []
    for t in agenda.get("tasks_due") or []:
        if _get(t, "id") and _get(t, "id") in overdue_ids:
            continue
        due = _local(_get(t, "due_at"), tz)
        if due is None or (day_start <= due < day_end):
            tasks_today.append(t)

    pending_requests = await _pending_requests(db, org_id, owner_user_id, agenda.get("pending_requests"))

    hitl = await _pending_hitl_count(db, org_id)

    lines = [_header("Agenda", day)]
    has_any = bool(events or overdue or tasks_today or pending_requests)

    if overdue:
        lines += ["", f"Atrasadas ({len(overdue)}):"]
        lines += [_task_line(t, tz) for t in overdue[:_OVERDUE_SHOW]]
        if len(overdue) > _OVERDUE_SHOW:
            lines.append(f"+{len(overdue) - _OVERDUE_SHOW} mais")

    if events:
        lines += ["", "Compromissos:"]
        lines += [f"- {_event_line(e, tz)}" for e in events]
    unavailable = agenda.get("unavailable") or []
    if unavailable:
        lines += ["", "Indisponível:"]
        lines += [f"- {_event_line(e, tz)}" for e in unavailable]

    if tasks_today:
        lines += ["", "Tarefas de hoje:"]
        lines += [_task_line(t, tz) for t in tasks_today]

    block_lines = _block_lines(agenda.get("task_blocks") or [], tz)
    if block_lines:
        lines += ["", "Bloqueios de tarefa:"] + block_lines

    gaps = agenda.get("free_gaps") or []
    if gaps:
        lines += [""]
        for gap in gaps:
            if isinstance(gap, (tuple, list)) and len(gap) == 2:
                lines.append(f"Livre: {_range(gap[0], gap[1], tz)}")

    if pending_requests:
        lines += ["", f"Pedidos de agenda pendentes ({len(pending_requests)}):"]
        lines += [_request_line(r, tz) for r in pending_requests]

    if hitl:
        lines += ["", f"Aprovações pendentes: {hitl}"]

    if not has_any:
        lines += ["", "Sem compromissos hoje, sem tarefas atrasadas e sem pedidos pendentes."]
    return "\n".join(lines)


async def _pending_requests(db, org_id, owner_user_id, agenda_pending) -> list:
    """All awaiting-decision requests. agenda_day only returns ones proposed
    for that day, so union it with proposed/countered from the listing."""
    merged: dict = {}
    for req in agenda_pending or []:
        merged[_get(req, "id") or id(req)] = req
    svc = _schedule_service()
    for status in ("proposed", "countered"):
        try:
            rows = await svc.list_schedule_requests(
                db, org_id, owner_user_id=owner_user_id, status=status, limit=50
            )
        except Exception:
            logger.debug("list_schedule_requests status=%s failed org=%s", status, org_id, exc_info=True)
            continue
        for req in rows or []:
            rstatus = _get(req, "status")
            if rstatus is not None and rstatus not in ("proposed", "countered"):
                continue
            merged[_get(req, "id") or id(req)] = req
    return list(merged.values())


async def _tasks_by_status(db, org_id, owner_user_id, status: str, **kw) -> list:
    svc = _schedule_service()
    try:
        rows = await svc.list_tasks(
            db, org_id, owner_user_id=owner_user_id, status=status, **kw
        )
        return list(rows or [])
    except Exception:
        logger.debug("list_tasks status=%s failed org=%s", status, org_id, exc_info=True)
    if "due_before" in kw:  # same service bug as _overdue_tasks; callers filter in python
        try:
            kw = {k: v for k, v in kw.items() if k != "due_before"}
            rows = await svc.list_tasks(
                db, org_id, owner_user_id=owner_user_id, status=status, **kw
            )
            return list(rows or [])
        except Exception:
            logger.debug("list_tasks fallback status=%s failed org=%s", status, org_id, exc_info=True)
    return []


async def build_evening_wrap(db, org_id, owner_user_id, day: date, tz_name: str = "America/Sao_Paulo") -> str:
    tz = _tz(tz_name)
    svc = _schedule_service()
    agenda = await svc.agenda_day(db, org_id, owner_user_id, day, tz_name=tz_name)
    tomorrow = await svc.agenda_day(db, org_id, owner_user_id, day + timedelta(days=1), tz_name=tz_name)
    day_start, day_end = _day_bounds(day, tz)

    events = sorted(
        agenda.get("events") or [],
        key=lambda e: _local(_get(e, "start_at") or _get(e, "start"), tz) or day_end,
    )

    # Carry-over: open tasks due today. Merge agenda list with list_tasks.
    carry_eligible = list(agenda.get("tasks_due") or [])
    try:
        open_tasks = await _tasks_by_status(
            db, org_id, owner_user_id, "open",
            due_before=day_end.astimezone(timezone.utc).replace(tzinfo=None), limit=1000,
        )
    except Exception:
        open_tasks = []
    by_id = {}
    for t in carry_eligible + open_tasks:
        tid = _get(t, "id")
        by_id[tid or id(t)] = t
    agenda_ids = {_get(t, "id") for t in carry_eligible if _get(t, "id")}
    carry = []
    for t in by_id.values():
        status = str(_get(t, "status") or "open")
        if status in ("done", "completed", "dropped", "cancelled", "canceled"):
            continue
        due = _local(_get(t, "due_at"), tz)
        if due is None and _get(t, "id") in agenda_ids:
            carry.append(t)
        elif due is not None and day_start <= due < day_end:
            carry.append(t)

    # Completed today: updated_at (TimestampMixin) falls on `day` locally.
    completed = {}
    for status in ("done", "completed"):
        for t in await _tasks_by_status(db, org_id, owner_user_id, status, limit=1000):
            completed[_get(t, "id") or id(t)] = t
    done_today = [
        t for t in completed.values()
        if (u := _local(_get(t, "updated_at"), tz)) is not None and day_start <= u < day_end
    ]

    tomorrow_events = tomorrow.get("events") or []
    pending_requests = await _pending_requests(db, org_id, owner_user_id, agenda.get("pending_requests"))

    lines = [_header("Resumo da noite", day), ""]
    lines.append(f"Eventos de hoje: {len(events)}")
    lines += [f"- {_event_line(e, tz)}" for e in events]
    lines += ["", f"Concluídas hoje: {len(done_today)}"]
    if carry:
        lines.append(f"Não concluídas de hoje ({len(carry)}) — passam para amanhã:")
        lines += [_task_line(t, tz) for t in carry]
    else:
        lines.append("Não concluídas de hoje: nenhuma — nada passa para amanhã.")
    lines += ["", f"Amanhã: {len(tomorrow_events)} evento(s) na agenda."]
    if pending_requests:
        lines.append(f"Pedidos de agenda pendentes: {len(pending_requests)}")
    return "\n".join(lines)


async def owner_user_ids(db, org_id) -> list[str]:
    """Owner/founder memberships first; otherwise every membership, in DB order."""
    try:
        from aios.db.models import OrganizationMembership

        rows = (
            await db.execute(
                select(OrganizationMembership).where(OrganizationMembership.org_id == org_id)
            )
        ).scalars().all()
    except Exception:
        logger.debug("owner discovery failed org=%s", org_id, exc_info=True)
        return []
    owners = [r for r in rows if (getattr(r, "role", "") or "").lower() in ("owner", "founder")]
    ordered = owners or list(rows)
    return [r.user_id for r in ordered if getattr(r, "user_id", None)]


async def send_morning_briefing(org_id, owner_user_id, *, tz_name: str = "America/Sao_Paulo", now=None) -> dict:
    from aios.db.engine import async_session
    from aios.db.models import Organization

    local_now = _resolve_now(now, tz_name)
    day = local_now.date()
    key = f"secretary_briefing_day:{owner_user_id}"
    async with async_session() as db:
        org = await db.get(Organization, org_id)
        if org is not None and (org.extra_data or {}).get(key) == day.isoformat():
            return {"sent": False, "reason": "already sent"}
        text = await build_day_briefing(db, org_id, owner_user_id, day, tz_name=tz_name)
        if org is not None:
            # Stamp before delivering: at-most-once (see operator_inbox._digest_due).
            org.extra_data = {**(org.extra_data or {}), key: day.isoformat()}
            await db.commit()
    delivery = await deliver_owner(org_id, text, urgency="info")
    return {
        "sent": bool(delivery.get("ok")) if isinstance(delivery, dict) else bool(delivery),
        "delivery": delivery,
        "text": text,
    }


async def send_evening_wrap(org_id, owner_user_id, *, tz_name: str = "America/Sao_Paulo", now=None) -> dict:
    from aios.db.engine import async_session
    from aios.db.models import Organization

    local_now = _resolve_now(now, tz_name)
    day = local_now.date()
    key = f"secretary_wrap_day:{owner_user_id}"
    async with async_session() as db:
        org = await db.get(Organization, org_id)
        if org is not None and (org.extra_data or {}).get(key) == day.isoformat():
            return {"sent": False, "reason": "already sent"}
        text = await build_evening_wrap(db, org_id, owner_user_id, day, tz_name=tz_name)
        if org is not None:
            org.extra_data = {**(org.extra_data or {}), key: day.isoformat()}
            await db.commit()
    delivery = await deliver_owner(org_id, text, urgency="info")
    return {
        "sent": bool(delivery.get("ok")) if isinstance(delivery, dict) else bool(delivery),
        "delivery": delivery,
        "text": text,
    }


async def fire_due_reminders(org_id, *, now=None, tz_name: str = "America/Sao_Paulo") -> dict:
    """Expire requests, claim due reminders (mark-before-send), deliver one batch.

    At-most-once tradeoff: each reminder is marked sent BEFORE the combined
    ``deliver_owner`` call, so a delivery failure loses that message instead
    of duplicating it on the next tick. Quiet hours skip without claiming,
    so they fire on the first tick after the window ends.
    """
    from aios.db.engine import async_session

    svc = _schedule_service()
    tz = _tz(tz_name)
    now_utc_naive = _utc_naive(now)
    local_now = _local(now_utc_naive, tz)
    quiet = local_now.hour >= _QUIET_START_HOUR or local_now.hour < _QUIET_END_HOUR

    events_sent = 0
    tasks_sent = 0
    skipped_quiet = 0
    texts: list[str] = []

    async with async_session() as db:
        try:
            await svc.expire_schedule_requests(db, org_id=org_id, now=now_utc_naive)
            # Service flushes only; commit so expiry persists even on the
            # quiet-hours early return below.
            await db.commit()
        except Exception:
            logger.exception("expire_schedule_requests failed org=%s", org_id)
            try:
                await db.rollback()
            except Exception:
                pass
        due = await svc.due_reminders(db, org_id, now_utc_naive) or {}
        event_pairs = due.get("events") or []
        due_tasks = due.get("tasks") or []

        if quiet:
            skipped_quiet = len(event_pairs) + len(due_tasks)
            return {"events_sent": 0, "tasks_sent": 0, "skipped_quiet": skipped_quiet}

        for pair in event_pairs:
            try:
                reminder, event = pair[0], pair[1]
            except Exception:
                continue
            try:
                await svc.mark_event_reminder_sent(db, _get(reminder, "id"))
            except Exception:
                logger.exception("mark_event_reminder_sent failed org=%s", org_id)
                continue
            events_sent += 1
            texts.append(format_reminder(event, tz_name=tz_name))
        for task in due_tasks:
            try:
                await svc.mark_task_reminded(db, _get(task, "id"), now_utc_naive)
            except Exception:
                logger.exception("mark_task_reminded failed org=%s", org_id)
                continue
            tasks_sent += 1
            texts.append(format_reminder(task, tz_name=tz_name))
        try:
            await db.commit()
        except Exception:
            logger.debug("reminder claim commit failed org=%s", org_id, exc_info=True)

    delivered = False
    if texts:
        try:
            delivery = await deliver_owner(org_id, "Lembretes:\n" + "\n".join(f"- {t}" for t in texts), urgency="info")
            delivered = bool(delivery.get("ok")) if isinstance(delivery, dict) else bool(delivery)
        except Exception:
            logger.exception("reminder delivery failed org=%s (already claimed)", org_id)
    return {
        "events_sent": events_sent,
        "tasks_sent": tasks_sent,
        "skipped_quiet": skipped_quiet,
        "delivered": delivered,
    }
