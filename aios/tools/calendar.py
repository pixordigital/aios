"""Native AIOS calendar tools (aios.core.schedule_service).

Replaces the Google Calendar service-account path: events, tasks and
availability all live in the org's own DB via the scheduling core. No
external provider, no credentials to configure — fail-closed only on
missing org context or invalid input.
"""

import contextlib
import logging
from datetime import date, datetime, timedelta, timezone

from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

_OVERLAP_OK_KINDS = ("unavailable", "focus")


def _parse_iso(dt_str: str) -> datetime:
    """Aware datetime from ISO-8601 (naive input assumed UTC, like before)."""
    s = (dt_str or "").strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        from dateutil.parser import isoparse  # type: ignore

        dt = isoparse(dt_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _naive_utc(dt: datetime) -> datetime:
    """Aware → naive UTC (the scheduling core stores naive UTC)."""
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _iso(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat() + ("Z" if value.tzinfo is None else "")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _org_of(tool) -> str:
    return getattr(tool, "_org_id", "") or ""


def _agent_of(tool) -> str:
    return getattr(tool, "_agent_id", "") or ""


def _owner_of(tool) -> str:
    # Runtime injects _actor_user_id (the asking user); _owner_user_id is
    # honored first if a caller ever sets it. "" = org-wide.
    return (
        getattr(tool, "_owner_user_id", "")
        or getattr(tool, "owner_user_id", "")
        or getattr(tool, "_actor_user_id", "")
        or ""
    )


def _first(obj, *names, default=None):
    for n in names:
        if isinstance(obj, dict):
            if obj.get(n) not in (None, ""):
                return obj[n]
        elif getattr(obj, n, None) not in (None, ""):
            return getattr(obj, n)
    return default


def _generic(obj):
    """Dict/object → plain dict with datetimes as ISO strings."""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, (datetime, date)):
        return _iso(obj)
    if isinstance(obj, dict):
        return {k: _generic(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_generic(v) for v in obj]
    return {
        k: _generic(v)
        for k, v in vars(obj).items()
        if not k.startswith("_")
    }


def _serialize_event(ev) -> dict:
    if isinstance(ev, dict):
        out = dict(ev)
    else:
        out = {
            "event_id": _first(ev, "id", "event_id", default=""),
            "title": _first(ev, "title", "summary", "name", default=""),
            "description": getattr(ev, "description", "") or "",
            "location": getattr(ev, "location", "") or "",
            "meeting_url": getattr(ev, "meeting_url", "") or "",
            "start": getattr(ev, "start_at", None) or getattr(ev, "start", None),
            "end": getattr(ev, "end_at", None) or getattr(ev, "end", None),
            "kind": getattr(ev, "kind", "") or "",
            "calendar_name": getattr(ev, "calendar_name", "") or "",
            "all_day": bool(getattr(ev, "all_day", False)),
            "status": getattr(ev, "status", "") or "",
            "timezone": getattr(ev, "timezone", "") or "",
            "owner_user_id": getattr(ev, "owner_user_id", "") or "",
            "owner_agent_id": getattr(ev, "owner_agent_id", "") or "",
            "deal_id": getattr(ev, "deal_id", None),
            "contact_id": getattr(ev, "contact_id", None),
            "source": getattr(ev, "source", "") or "",
            "recurrence": getattr(ev, "recurrence", None),
        }
    out["event_id"] = out.get("event_id") or out.get("id") or ""
    out.setdefault("id", out["event_id"])
    out["start"] = _iso(out.get("start"))
    out["end"] = _iso(out.get("end"))
    out.setdefault("link", out.get("meeting_url") or "")
    return out


def _serialize_task(task) -> dict:
    if isinstance(task, dict):
        out = dict(task)
    else:
        out = {
            "id": _first(task, "id", "task_id", default=""),
            "title": getattr(task, "title", "") or "",
            "notes": getattr(task, "notes", "") or "",
            "due_at": getattr(task, "due_at", None),
            "remind_at": getattr(task, "remind_at", None),
            "status": getattr(task, "status", "") or "",
            "priority": getattr(task, "priority", None),
            "block_start": getattr(task, "block_start", None),
            "block_end": getattr(task, "block_end", None),
            "owner_user_id": getattr(task, "owner_user_id", "") or "",
            "deal_id": getattr(task, "deal_id", None),
            "event_id": getattr(task, "event_id", None),
            "source": getattr(task, "source", "") or "",
        }
    out["id"] = out.get("id") or out.get("task_id") or ""
    for k in ("due_at", "remind_at", "block_start", "block_end"):
        if k in out:
            out[k] = _iso(out[k])
    return out


def _svc():
    from aios.core import schedule_service

    return schedule_service


@contextlib.asynccontextmanager
async def _db_session():
    from aios.db.engine import async_session

    async with async_session() as db:
        try:
            yield db
            await db.commit()
        except Exception:
            await db.rollback()
            raise


async def _alternatives(svc, db, org_id: str, duration_min: int, from_naive, owner: str) -> list:
    try:
        slots = await svc.next_free_slots(
            db, org_id, duration_min, from_naive,
            owner_user_id=owner or None, count=3,
        )
        return [_iso(s) for s in (slots or [])]
    except Exception:
        logger.debug("next_free_slots failed for alternatives", exc_info=True)
        return []


_WEEKDAYS_PT = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")


def _pt_when(start_aware, tz_name: str) -> str:
    try:
        from zoneinfo import ZoneInfo

        local = start_aware.astimezone(ZoneInfo(tz_name))
    except Exception:
        local = start_aware
    return f"{_WEEKDAYS_PT[local.weekday()]} {local.day:02d}/{local.month:02d} {local:%H:%M}"


async def _notify_owner_booked(org_id, *, title, start_aware, tz_name, meeting_url, guest_label):
    """Best-effort Slack notify to the owner after a booking commits.

    Never raises — a notify failure must not fail (or roll back) the booking.
    """
    try:
        from aios.core.owner_notify import deliver_owner

        msg = (
            f"📅 Reunião agendada: {title} — {_pt_when(start_aware, tz_name)} ({tz_name})\n"
            f"Link: {meeting_url or '—'}\n"
            f"Convidado: {guest_label}"
        )
        await deliver_owner(org_id, msg)
    except Exception:
        logger.debug("owner notify (booking) falhou", exc_info=True)


def _guest_label(name: str, email: str) -> str:
    name, email = (name or "").strip(), (email or "").strip()
    if name and email:
        return f"{name} <{email}>"
    return name or email


def _offsets(raw) -> tuple:
    if raw is None:
        return (60,)
    if isinstance(raw, str):
        raw = [p for p in raw.replace(";", ",").split(",") if p.strip()]
    try:
        vals = tuple(int(x) for x in raw)
    except Exception:
        return (60,)
    return vals or (60,)


class CalendarCreateEventInput(BaseModel):
    title: str = Field(description="Título do evento")
    datetime_iso: str = Field(description="Início ISO-8601 ex: 2026-09-15T14:00:00-03:00")
    duration_min: int = Field(default=30, ge=5, le=480, description="Duração em minutos")
    attendee_email: str = Field(default="", description="Email do convidado")
    attendee_name: str = Field(default="", description="Nome do convidado")
    description: str = Field(default="", description="Agenda do evento")
    location: str = Field(default="", description="Local do evento")
    meeting_url: str = Field(default="", description="Link da reunião (Meet/Zoom/...)")
    timezone: str = Field(default="America/Sao_Paulo", description="IANA timezone do evento")
    kind: str = Field(default="meeting", description="meeting|unavailable|focus|open_for_agents")
    reminder_offsets_min: list[int] = Field(
        default_factory=lambda: [60], description="Lembretes (min antes do início)"
    )


class CalendarTool(BaseTool):
    name = "calendar_create_event"
    description = "Cria evento no calendário nativo AIOS. Rejeita horário ocupado (kind meeting) retornando alternativas."
    input_model = CalendarCreateEventInput

    async def run(
        self,
        title: str,
        datetime_iso: str,
        duration_min: int = 30,
        attendee_email: str = "",
        attendee_name: str = "",
        description: str = "",
        location: str = "",
        meeting_url: str = "",
        timezone: str = "America/Sao_Paulo",
        kind: str = "meeting",
        reminder_offsets_min=None,
    ) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        if not (title or "").strip():
            return {"ok": False, "error": "title obrigatório"}
        try:
            start_aware = _parse_iso(datetime_iso)
            start_naive = _naive_utc(start_aware)
        except Exception:
            return {"ok": False, "error": f"datetime_iso inválido: {datetime_iso}"}
        duration_min = max(5, min(480, int(duration_min or 30)))
        end_naive = start_naive + timedelta(minutes=duration_min)
        kind = (kind or "meeting").strip().lower()
        owner = _owner_of(self)
        agent_id = _agent_of(self)
        attendees = None
        if (attendee_email or "").strip() or (attendee_name or "").strip():
            attendees = [{"name": (attendee_name or "").strip(), "email": (attendee_email or "").strip()}]
        result = None
        try:
            async with _db_session() as db:
                svc = _svc()
                if kind not in _OVERLAP_OK_KINDS:
                    chk = await svc.is_free(
                        db, org_id, start_naive, end_naive, owner_user_id=owner or None
                    )
                    if chk and chk.get("free") is False:
                        alts = await _alternatives(svc, db, org_id, duration_min, start_naive, owner)
                        return {
                            "ok": False,
                            "error": "slot busy",
                            "conflicts": _generic(chk.get("conflicts") or []),
                            "alternatives": alts,
                        }
                final_meeting_url = (meeting_url or "")[:500]
                meet_provider = ""
                if kind == "meeting" and attendees:
                    from aios.core.meet_link import resolve_meeting_url

                    final_meeting_url, meet_provider = await resolve_meeting_url(
                        db, org_id,
                        existing_url=final_meeting_url,
                        summary=title.strip(),
                        start_at=start_aware,
                        end_at=start_aware + timedelta(minutes=duration_min),
                        timezone_name=timezone or "America/Sao_Paulo",
                    )
                    final_meeting_url = (final_meeting_url or "")[:500]
                ev = await svc.create_event(
                    db, org_id,
                    title=title.strip(),
                    start_at=start_naive,
                    end_at=end_naive,
                    owner_user_id=owner,
                    owner_agent_id=agent_id,
                    timezone=timezone or "America/Sao_Paulo",
                    kind=kind,
                    description=(description or "")[:2000],
                    location=(location or "")[:255],
                    meeting_url=final_meeting_url,
                    attendees=attendees,
                    reminder_offsets_min=_offsets(reminder_offsets_min),
                    source="manual",
                    created_by=agent_id,
                )
                result = {
                    "ok": True,
                    "provider": "aios_native",
                    "event_id": _first(ev, "id", "event_id", default=""),
                    "title": title.strip(),
                    "start": _iso(start_naive),
                    "end": _iso(end_naive),
                    "kind": kind,
                    "attendee_email": attendee_email,
                    "meeting_url": final_meeting_url or None,
                }
                if meet_provider:
                    result["meeting_provider"] = meet_provider
                if meet_provider == "google_meet_failed":
                    result["meet_error"] = "google_meet_failed"
            # _db_session committed on exit — notify only after the booking stuck.
            if result is not None and attendees:
                await _notify_owner_booked(
                    org_id,
                    title=title.strip(),
                    start_aware=start_aware,
                    tz_name=timezone or "America/Sao_Paulo",
                    meeting_url=final_meeting_url,
                    guest_label=_guest_label(attendee_name, attendee_email),
                )
                return result
            return result or {"ok": False, "error": "falha ao criar evento"}
        except Exception as e:
            logger.warning("aios_native calendar create falhou: %s", e)
            return {"ok": False, "error": f"falha ao criar evento: {e}"}


class CalendarAvailabilityInput(BaseModel):
    date: str = Field(description="Dia YYYY-MM-DD no fuso informado")
    timezone: str = Field(default="America/Sao_Paulo", description="IANA timezone")
    work_start: str = Field(default="08:00", description="Início do expediente HH:MM")
    work_end: str = Field(default="18:00", description="Fim do expediente HH:MM")


def _busy_range(item) -> tuple[datetime | None, datetime | None, str]:
    start = _first(item, "start", "start_at", "block_start", "proposed_start")
    end = _first(item, "end", "end_at", "block_end", "proposed_end")
    title = _first(item, "title", "summary", "name", default="Busy") or "Busy"

    def _to_naive(v):
        if isinstance(v, datetime):
            return _naive_utc(v)
        if isinstance(v, str) and v:
            try:
                return _naive_utc(_parse_iso(v))
            except Exception:
                return None
        return None

    return _to_naive(start), _to_naive(end), str(title)


class CalendarAvailabilityTool(BaseTool):
    name = "calendar_check_availability"
    description = "Retorna horários ocupados e janelas livres num dia (calendário nativo AIOS)."
    input_model = CalendarAvailabilityInput

    async def run(
        self,
        date: str,
        timezone: str = "America/Sao_Paulo",
        work_start: str = "08:00",
        work_end: str = "18:00",
    ) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo(timezone or "America/Sao_Paulo")
            day = datetime.strptime((date or "").strip(), "%Y-%m-%d").date()
            hs, ms = (work_start or "08:00").split(":")[:2]
            he, me = (work_end or "18:00").split(":")[:2]
            w_start = _naive_utc(datetime(day.year, day.month, day.day, int(hs), int(ms), tzinfo=tz))
            w_end = _naive_utc(datetime(day.year, day.month, day.day, int(he), int(me), tzinfo=tz))
        except Exception:
            return {"ok": False, "error": f"data/horário inválidos: {date} {work_start}-{work_end}"}
        try:
            async with _db_session() as db:
                svc = _svc()
                # owner None = org-wide (service filters literally on ""; verified agenda_day)
                ag = await svc.agenda_day(db, org_id, _owner_of(self) or None, day, tz_name=timezone)
                busy: list[dict] = []
                seen = set()
                for key in ("events", "unavailable", "task_blocks"):
                    for item in (ag.get(key) if isinstance(ag, dict) else None) or []:
                        s, e, t = _busy_range(item)
                        if s is None or e is None:
                            continue
                        s, e = max(s, w_start), min(e, w_end)
                        if e <= s or (s, e, t) in seen:
                            continue
                        seen.add((s, e, t))
                        busy.append({"start": _iso(s), "end": _iso(e), "title": t, "_s": s, "_e": e})
                busy.sort(key=lambda b: b["_s"])
                free = []
                cursor = w_start
                for b in busy:
                    if b["_s"] > cursor:
                        free.append({"start": _iso(cursor), "end": _iso(b["_s"])})
                    cursor = max(cursor, b["_e"])
                if cursor < w_end:
                    free.append({"start": _iso(cursor), "end": _iso(w_end)})
                for b in busy:
                    b.pop("_s"), b.pop("_e")
                return {"ok": True, "date": date, "busy": busy, "free": free}
        except Exception as e:
            logger.warning("aios_native availability falhou: %s", e)
            return {"ok": False, "error": f"falha ao consultar disponibilidade: {e}"}


class CalendarListInput(BaseModel):
    time_min: str = Field(default="", description="De (ISO-8601, default agora)")
    time_max: str = Field(default="", description="Até (ISO-8601, default +7 dias)")
    max_results: int = Field(default=20, ge=1, le=100)


class CalendarListTool(BaseTool):
    name = "calendar_list_events"
    description = "Lista eventos do calendário nativo AIOS num intervalo."
    input_model = CalendarListInput

    async def run(self, time_min: str = "", time_max: str = "", max_results: int = 20) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        try:
            now = datetime.now(timezone.utc)
            tmin = _parse_iso(time_min) if (time_min or "").strip() else now
            tmax = _parse_iso(time_max) if (time_max or "").strip() else now + timedelta(days=7)
            max_results = max(1, min(100, int(max_results or 20)))
        except Exception:
            return {"ok": False, "error": "intervalo inválido"}
        try:
            async with _db_session() as db:
                svc = _svc()
                rows = await svc.list_events(
                    db, org_id, _naive_utc(tmin), _naive_utc(tmax)
                )
                events = [_serialize_event(r) for r in (rows or [])][:max_results]
                return {"ok": True, "events": events, "count": len(events)}
        except Exception as e:
            logger.warning("aios_native calendar list falhou: %s", e)
            return {"ok": False, "error": f"falha ao listar eventos: {e}"}


class CalendarUpdateEventInput(BaseModel):
    event_id: str = Field(description="ID do evento")
    title: str = Field(default="", description="Novo título")
    description: str = Field(default="", description="Nova descrição")
    location: str = Field(default="", description="Novo local")
    meeting_url: str = Field(default="", description="Novo link de reunião")
    kind: str = Field(default="", description="meeting|unavailable|focus|open_for_agents")
    timezone: str = Field(default="", description="IANA timezone")
    attendee_email: str = Field(default="", description="Email do convidado (substitui attendees)")
    attendee_name: str = Field(default="", description="Nome do convidado")
    new_start_iso: str = Field(default="", description="Novo início ISO-8601 (remarca)")
    new_end_iso: str = Field(default="", description="Novo fim ISO-8601 (default: mesma duração)")
    duration_min: int = Field(default=0, description="Duração se new_end_iso vazio")
    reminder_offsets_min: list[int] = Field(default_factory=list, description="Lembretes (min antes)")


class CalendarUpdateEventTool(BaseTool):
    name = "calendar_update_event"
    description = "Atualiza campos de um evento ou remarca (new_start_iso) no calendário nativo AIOS."
    input_model = CalendarUpdateEventInput

    async def run(
        self,
        event_id: str,
        title: str = "",
        description: str = "",
        location: str = "",
        meeting_url: str = "",
        kind: str = "",
        timezone: str = "",
        attendee_email: str = "",
        attendee_name: str = "",
        new_start_iso: str = "",
        new_end_iso: str = "",
        duration_min: int = 0,
        reminder_offsets_min=None,
    ) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        if not (event_id or "").strip():
            return {"ok": False, "error": "event_id obrigatório"}
        fields: dict = {}
        if (title or "").strip():
            fields["title"] = title.strip()
        if description:
            fields["description"] = description[:2000]
        if location:
            fields["location"] = location[:255]
        if meeting_url:
            fields["meeting_url"] = meeting_url[:500]
        if (kind or "").strip():
            fields["kind"] = kind.strip().lower()
        if (timezone or "").strip():
            fields["timezone"] = timezone.strip()
        # shortcut: service has no attendee-update API (update_event rejects
        # "attendees"); attendee_* accepted for schema compat, not applied.
        if reminder_offsets_min:
            fields["reminder_offsets_min"] = _offsets(reminder_offsets_min)
        try:
            async with _db_session() as db:
                svc = _svc()
                result = None
                if fields:
                    result = await svc.update_event(
                        db, org_id, event_id, actor_id=_agent_of(self), **fields
                    )
                if (new_start_iso or "").strip():
                    ns = _naive_utc(_parse_iso(new_start_iso))
                    if (new_end_iso or "").strip():
                        ne = _naive_utc(_parse_iso(new_end_iso))
                    elif duration_min and int(duration_min) > 0:
                        ne = ns + timedelta(minutes=int(duration_min))
                    else:
                        cur = await svc.get_event(db, org_id, event_id)
                        cs = _first(cur, "start_at", "start")
                        ce = _first(cur, "end_at", "end")
                        if isinstance(cs, datetime) and isinstance(ce, datetime):
                            ne = ns + (_naive_utc(ce) - _naive_utc(cs))
                        else:
                            ne = ns + timedelta(minutes=30)
                    result = await svc.reschedule_event(
                        db, org_id, event_id, ns, ne, actor_id=_agent_of(self)
                    )
                if result is None and not fields and not (new_start_iso or "").strip():
                    return {"ok": False, "error": "nada para atualizar: informe campos ou new_start_iso"}
                if result is False:
                    return {"ok": False, "error": "evento não encontrado"}
                return {
                    "ok": True,
                    "event_id": event_id,
                    "event": _serialize_event(result) if result else {"event_id": event_id},
                }
        except Exception as e:
            logger.warning("aios_native calendar update falhou: %s", e)
            return {"ok": False, "error": f"falha ao atualizar evento: {e}"}


class CalendarCancelEventInput(BaseModel):
    event_id: str = Field(description="ID do evento")


class CalendarCancelEventTool(BaseTool):
    name = "calendar_cancel_event"
    description = "Cancela um evento no calendário nativo AIOS."
    input_model = CalendarCancelEventInput

    async def run(self, event_id: str) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        if not (event_id or "").strip():
            return {"ok": False, "error": "event_id obrigatório"}
        try:
            async with _db_session() as db:
                svc = _svc()
                res = await svc.cancel_event(db, org_id, event_id, actor_id=_agent_of(self))
                if res is False:
                    return {"ok": False, "error": "evento não encontrado"}
                return {"ok": True, "cancelled": event_id}
        except Exception as e:
            logger.warning("aios_native calendar cancel falhou: %s", e)
            return {"ok": False, "error": f"falha ao cancelar evento: {e}"}


TOOL_REGISTRY["calendar_create_event"] = {"code_reference": "aios.tools.calendar.CalendarTool"}
TOOL_REGISTRY["calendar_check_availability"] = {
    "code_reference": "aios.tools.calendar.CalendarAvailabilityTool"
}
TOOL_REGISTRY["calendar_list_events"] = {"code_reference": "aios.tools.calendar.CalendarListTool"}
TOOL_REGISTRY["calendar_update_event"] = {
    "code_reference": "aios.tools.calendar.CalendarUpdateEventTool"
}
TOOL_REGISTRY["calendar_cancel_event"] = {
    "code_reference": "aios.tools.calendar.CalendarCancelEventTool"
}
