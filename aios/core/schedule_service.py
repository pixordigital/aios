"""Native scheduling core: events, reminders, tasks, event types, agent requests.

Replaces Google Calendar + Cal.com. All datetimes stored naive UTC; every
public function accepts aware or naive input and normalizes via _utc_naive.
Write functions flush but do NOT commit — the caller owns the transaction
(tests and tools commit).
"""

import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from aios.db.models import (
    CalendarEvent,
    EventAttendee,
    EventReminder,
    PersonalTask,
    ScheduleEventType,
    ScheduleRequest,
)

EVENT_KINDS = ("meeting", "unavailable", "focus", "open_for_agents")
BUSY_KINDS = ("meeting", "unavailable", "focus")
_DEFAULT_TZ = "America/Sao_Paulo"
_MAX_OCCURRENCES = 500


def _utc_naive(dt):
    if dt is None:
        return None
    if isinstance(dt, datetime) and dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _tz(name):
    try:
        return ZoneInfo(name or _DEFAULT_TZ)
    except Exception:
        return timezone.utc


def _to_utc_naive(dt):
    return _utc_naive(dt)


def _from_local(local_dt, tz_name):
    return local_dt.replace(tzinfo=_tz(tz_name)).astimezone(timezone.utc).replace(tzinfo=None)


def _parse_hm(value):
    parts = str(value).split(":")
    return time(int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end and b_start < a_end


# --------------------------------------------------------------------------
# Recurrence expansion (pure)
# --------------------------------------------------------------------------

def expand_recurrence(event, window_start, window_end, skip_starts=frozenset()):
    """Occurrences of event overlapping [window_start, window_end) as (start, end).

    skip_starts: occurrence starts (naive UTC) overridden by exception rows.
    """
    ws = _utc_naive(window_start)
    we = _utc_naive(window_end)
    start = _utc_naive(_get(event, "start_at"))
    end = _utc_naive(_get(event, "end_at"))
    if start is None or end is None:
        return []
    _skip = {_utc_naive(s) for s in (skip_starts or ())}
    duration = end - start
    rec = _get(event, "recurrence")
    if not rec or not isinstance(rec, dict):
        return [(start, end)] if start not in _skip and _overlaps(start, end, ws, we) else []
    try:
        from dateutil.rrule import DAILY, MONTHLY, WEEKLY, rrule
    except ImportError:
        return [(start, end)] if start not in _skip and _overlaps(start, end, ws, we) else []
    freq_map = {"daily": DAILY, "weekly": WEEKLY, "monthly": MONTHLY}
    freq = freq_map.get(str(rec.get("freq") or "").lower())
    if freq is None:
        return [(start, end)] if start not in _skip and _overlaps(start, end, ws, we) else []
    interval = int(rec.get("interval") or 1)
    if interval < 1:
        interval = 1
    count = rec.get("count")
    until_raw = rec.get("until")
    until = None
    if until_raw:
        if isinstance(until_raw, datetime):
            until = _utc_naive(until_raw)
        else:
            txt = str(until_raw).replace("Z", "+00:00")
            try:
                until = _utc_naive(datetime.fromisoformat(txt))
            except ValueError:
                until = None
    rule_kwargs = {"interval": interval}
    if count:
        rule_kwargs["count"] = int(count)
    if until is not None:
        rule_kwargs["until"] = until
    rule = rrule(freq, dtstart=start, **rule_kwargs)
    out = []
    for occ_start in rule.between(ws - duration, we, inc=True):
        occ_start = _utc_naive(occ_start)
        if occ_start in _skip:
            continue
        occ_end = occ_start + duration
        if _overlaps(occ_start, occ_end, ws, we):
            out.append((occ_start, occ_end))
            if len(out) >= _MAX_OCCURRENCES:
                break
    return out


# --------------------------------------------------------------------------
# Reminders
# --------------------------------------------------------------------------

async def _infer_reminder_cfg(db, event, now):
    rows = (await db.execute(
        select(EventReminder).where(
            EventReminder.event_id == event.id,
            EventReminder.sent_at.is_(None),
            EventReminder.remind_at > now,
        )
    )).scalars().all()
    offsets = sorted({int((event.start_at - r.remind_at).total_seconds() // 60) for r in rows})
    channels = list(rows[0].channels or []) if rows else ["slack"]
    return (tuple(offsets) if offsets else (60,)), tuple(channels)


async def _rebuild_reminders(db, event, reminder_offsets_min=None, channels=None, now=None):
    now = now or _now()
    if reminder_offsets_min is None or channels is None:
        inf_offsets, inf_channels = await _infer_reminder_cfg(db, event, now)
        if reminder_offsets_min is None:
            reminder_offsets_min = inf_offsets
        if channels is None:
            channels = inf_channels
    rows = (await db.execute(
        select(EventReminder).where(
            EventReminder.event_id == event.id,
            EventReminder.sent_at.is_(None),
            EventReminder.remind_at > now,
        )
    )).scalars().all()
    for r in rows:
        await db.delete(r)
    for offset in reminder_offsets_min or ():
        remind_at = event.start_at - timedelta(minutes=int(offset))
        if remind_at > now:
            db.add(EventReminder(
                org_id=event.org_id, event_id=event.id,
                remind_at=remind_at, channels=list(channels or ()), sent_at=None,
            ))
    await db.flush()


def _materialize_reminders(db, event, reminder_offsets_min, channels, now):
    for offset in reminder_offsets_min or ():
        remind_at = event.start_at - timedelta(minutes=int(offset))
        if remind_at > now:
            db.add(EventReminder(
                org_id=event.org_id, event_id=event.id,
                remind_at=remind_at, channels=list(channels or ()), sent_at=None,
            ))


# --------------------------------------------------------------------------
# Events CRUD
# --------------------------------------------------------------------------

async def create_event(db: AsyncSession, org_id, *, title, start_at, end_at,
                       owner_user_id="", owner_agent_id="", calendar_name="Pessoal",
                       kind="meeting", timezone=_DEFAULT_TZ, all_day=False,
                       description="", location="", meeting_url="", attendees=None,
                       reminder_offsets_min=(60,), channels=("slack",),
                       deal_id=None, contact_id=None, source="manual",
                       created_by="", recurrence=None, extra_data=None) -> CalendarEvent:
    """Flush only — caller commits."""
    if not str(title or "").strip():
        raise ValueError("missing: title")
    if kind not in EVENT_KINDS:
        raise ValueError(f"invalid kind: {kind}")
    start = _utc_naive(start_at)
    end = _utc_naive(end_at)
    if all_day and end == start:
        end = start + timedelta(days=1)
    if not end > start:
        raise ValueError("end_at must be after start_at")
    event = CalendarEvent(
        org_id=org_id, owner_user_id=owner_user_id or "", owner_agent_id=owner_agent_id or "",
        calendar_name=calendar_name or "Pessoal", kind=kind, title=str(title).strip(),
        description=description or "", location=location or "", meeting_url=meeting_url or "",
        start_at=start, end_at=end, timezone=timezone or _DEFAULT_TZ,
        all_day=bool(all_day), status="confirmed", recurrence=recurrence,
        source=source or "manual", deal_id=deal_id, contact_id=contact_id,
        created_by=created_by or "", extra_data=extra_data or {},
    )
    db.add(event)
    await db.flush()
    _materialize_reminders(db, event, reminder_offsets_min, channels, _now())
    for att in attendees or ():
        db.add(EventAttendee(
            org_id=org_id, event_id=event.id,
            name=str(_get(att, "name", "") or ""),
            email=str(_get(att, "email", "") or ""),
            phone=str(_get(att, "phone", "") or ""),
            response_status=str(_get(att, "response_status", "unknown") or "unknown"),
        ))
    await db.flush()
    return event


async def get_event(db: AsyncSession, org_id, event_id) -> CalendarEvent | None:
    res = await db.execute(select(CalendarEvent).where(
        CalendarEvent.id == event_id, CalendarEvent.org_id == org_id))
    return res.scalars().first()


_EVENT_UPDATE_FIELDS = {
    "title", "description", "location", "meeting_url", "start_at", "end_at",
    "timezone", "all_day", "kind", "calendar_name", "status", "recurrence",
    "owner_user_id", "owner_agent_id", "deal_id", "contact_id",
}
_DATETIME_FIELDS = {"start_at", "end_at"}


def _validated_fields(fields):
    """Whitelist + normalize update fields (datetimes -> naive UTC)."""
    out = {}
    for key, value in fields.items():
        if key not in _EVENT_UPDATE_FIELDS:
            raise ValueError(f"field not updatable: {key}")
        if key in _DATETIME_FIELDS and value is not None:
            value = _utc_naive(value)
        if key == "title" and not str(value or "").strip():
            raise ValueError("missing: title")
        if key == "kind" and value not in EVENT_KINDS:
            raise ValueError(f"invalid kind: {value}")
        out[key] = value
    return out


async def get_exception(db: AsyncSession, org_id, series_id, occurrence_start) -> CalendarEvent | None:
    occ = _utc_naive(occurrence_start)
    res = await db.execute(select(CalendarEvent).where(
        CalendarEvent.org_id == org_id,
        CalendarEvent.exception_of_id == series_id,
        CalendarEvent.occurrence_start == occ,
    ).order_by(CalendarEvent.created_at, CalendarEvent.id))
    return res.scalars().first()


async def _exception_skip_map(db, org_id, series_ids):
    """series_id -> {occurrence_start} for ALL exception rows (any status).

    Cancelled exceptions are deletion overrides: the series occurrence must
    stay skipped even though the exception row itself is filtered from lists.
    """
    ids = [s for s in dict.fromkeys(series_ids or ()) if s]
    if not ids:
        return {}
    rows = (await db.execute(select(CalendarEvent).where(
        CalendarEvent.org_id == org_id,
        CalendarEvent.exception_of_id.in_(ids),
        CalendarEvent.occurrence_start.is_not(None),
    ))).scalars().all()
    out: dict = {}
    for r in rows:
        out.setdefault(r.exception_of_id, set()).add(_utc_naive(r.occurrence_start))
    return out


async def _make_exception(db, org_id, series, occurrence_start, *, overrides=None, actor_id="") -> CalendarEvent:
    """Single-occurrence override row for one occurrence of a recurring series."""
    overrides = dict(overrides or {})
    reminder_offsets = overrides.pop("reminder_offsets_min", None)
    reminder_channels = overrides.pop("channels", None)
    overrides.pop("recurrence", None)  # exceptions never recur
    extra = overrides.pop("extra_data", None)  # not in update whitelist; copy-only field
    validated = _validated_fields(overrides)
    occ = _utc_naive(occurrence_start)
    duration = _utc_naive(series.end_at) - _utc_naive(series.start_at)
    exc = CalendarEvent(
        org_id=org_id,
        owner_user_id=series.owner_user_id or "",
        owner_agent_id=series.owner_agent_id or "",
        calendar_name=series.calendar_name or "Pessoal",
        kind=series.kind or "meeting",
        title=series.title,
        description=series.description or "",
        location=series.location or "",
        meeting_url=series.meeting_url or "",
        start_at=occ,
        end_at=occ + duration,
        timezone=series.timezone or _DEFAULT_TZ,
        all_day=bool(series.all_day),
        status="confirmed",
        recurrence=None,
        exception_of_id=series.id,
        occurrence_start=occ,
        source="occurrence_override",
        deal_id=series.deal_id,
        contact_id=series.contact_id,
        created_by=actor_id or series.created_by or "",
        extra_data=dict(extra) if isinstance(extra, dict) else dict(series.extra_data or {}),
    )
    for key, value in validated.items():
        setattr(exc, key, value)
    if exc.all_day and exc.end_at == exc.start_at:
        exc.end_at = exc.start_at + timedelta(days=1)
    if not str(exc.title or "").strip():
        raise ValueError("missing: title")
    if not exc.end_at > exc.start_at:
        raise ValueError("end_at must be after start_at")
    db.add(exc)
    await db.flush()
    atts = (await db.execute(
        select(EventAttendee).where(EventAttendee.event_id == series.id)
    )).scalars().all()
    for a in atts:
        db.add(EventAttendee(
            org_id=org_id, event_id=exc.id, name=a.name or "", email=a.email or "",
            phone=a.phone or "", response_status=a.response_status or "unknown",
        ))
    await db.flush()
    if exc.status != "cancelled":
        if reminder_offsets is None or reminder_channels is None:
            inf_offsets, inf_channels = await _infer_reminder_cfg(db, series, _now())
            if reminder_offsets is None:
                # _infer only sees future unsent series reminders; when those
                # already fired, fall back to historical offsets instead of
                # silently defaulting to (60,).
                _any_rows = (await db.execute(
                    select(EventReminder).where(EventReminder.event_id == series.id)
                )).scalars().all()
                _any_offsets = sorted({
                    int((_utc_naive(series.start_at) - _utc_naive(r.remind_at)).total_seconds() // 60)
                    for r in _any_rows
                })
                reminder_offsets = inf_offsets if inf_offsets != (60,) else (tuple(_any_offsets) if _any_offsets else inf_offsets)
            if reminder_channels is None:
                reminder_channels = inf_channels
        await _rebuild_reminders(db, exc, reminder_offsets, reminder_channels)
    return exc


async def update_event(db: AsyncSession, org_id, event_id, *, actor_id="", occurrence_start=None, **fields) -> CalendarEvent:
    event = await get_event(db, org_id, event_id)
    if event is None:
        raise ValueError(f"event not found: {event_id}")
    offsets = fields.pop("reminder_offsets_min", None)
    channels = fields.pop("channels", None)
    validated = _validated_fields(fields)
    if occurrence_start is not None:
        if not event.recurrence:
            raise ValueError("occurrence_start requires a recurring event")
        validated.pop("recurrence", None)  # exceptions never recur
        occ = _utc_naive(occurrence_start)
        exc = await get_exception(db, org_id, event.id, occ)
        if exc is not None:
            # Idempotent re-edit: update the existing override row in place.
            for key, value in validated.items():
                setattr(exc, key, value)
            if "status" not in validated:
                exc.status = "confirmed"
            if exc.all_day and exc.end_at == exc.start_at:
                exc.end_at = exc.start_at + timedelta(days=1)
            if not exc.end_at > exc.start_at:
                raise ValueError("end_at must be after start_at")
            await db.flush()
            if "start_at" in validated or offsets is not None or channels is not None:
                await _rebuild_reminders(db, exc, offsets, channels)
            return exc
        overrides = dict(validated)
        if offsets is not None:
            overrides["reminder_offsets_min"] = offsets
        if channels is not None:
            overrides["channels"] = channels
        return await _make_exception(db, org_id, event, occ, overrides=overrides, actor_id=actor_id)
    rebuild = offsets is not None or channels is not None
    for key, value in validated.items():
        setattr(event, key, value)
        if key == "start_at":
            rebuild = True
    if event.all_day and event.end_at == event.start_at:
        event.end_at = event.start_at + timedelta(days=1)
    if not event.end_at > event.start_at:
        raise ValueError("end_at must be after start_at")
    await db.flush()
    if rebuild:
        await _rebuild_reminders(db, event, offsets, channels)
    return event


async def cancel_event(db: AsyncSession, org_id, event_id, actor_id="", occurrence_start=None) -> bool:
    event = await get_event(db, org_id, event_id)
    if event is None:
        return False
    if occurrence_start is not None:
        if not event.recurrence:
            raise ValueError("occurrence_start requires a recurring event")
        occ = _utc_naive(occurrence_start)
        exc = await get_exception(db, org_id, event.id, occ)
        if exc is not None:
            exc.status = "cancelled"
            await db.flush()
            return True
        # Cancelled exception row = deletion override that skips the occurrence.
        await _make_exception(db, org_id, event, occ,
                              overrides={"status": "cancelled"}, actor_id=actor_id)
        return True
    event.status = "cancelled"
    await db.flush()
    return True


async def reschedule_event(db: AsyncSession, org_id, event_id, new_start, new_end=None, actor_id="", occurrence_start=None) -> CalendarEvent:
    event = await get_event(db, org_id, event_id)
    if event is None:
        raise ValueError(f"event not found: {event_id}")
    start = _utc_naive(new_start)
    if occurrence_start is not None:
        if not event.recurrence:
            raise ValueError("occurrence_start requires a recurring event")
        occ = _utc_naive(occurrence_start)
        if new_end is not None:
            end = _utc_naive(new_end)
        else:
            end = start + (event.end_at - event.start_at)
        if not end > start:
            raise ValueError("end_at must be after start_at")
        exc = await get_exception(db, org_id, event.id, occ)
        if exc is not None:
            exc.start_at = start
            exc.end_at = end
            exc.status = "confirmed"
            await db.flush()
            await _rebuild_reminders(db, exc)
            return exc
        return await _make_exception(db, org_id, event, occ,
                                     overrides={"start_at": start, "end_at": end},
                                     actor_id=actor_id)
    if new_end is not None:
        end = _utc_naive(new_end)
    else:
        end = start + (event.end_at - event.start_at)
    if not end > start:
        raise ValueError("end_at must be after start_at")
    event.start_at = start
    event.end_at = end
    await db.flush()
    await _rebuild_reminders(db, event)
    return event


async def list_events(db: AsyncSession, org_id, window_start, window_end, *,
                      owner_user_id=None, kinds=None, include_cancelled=False) -> list[dict]:
    ws = _utc_naive(window_start)
    we = _utc_naive(window_end)
    conds = [
        CalendarEvent.org_id == org_id,
        CalendarEvent.start_at < we,
        or_(CalendarEvent.end_at > ws, CalendarEvent.recurrence.is_not(None)),
    ]
    if not include_cancelled:
        conds.append(CalendarEvent.status == "confirmed")
    if owner_user_id is not None:
        conds.append(CalendarEvent.owner_user_id == owner_user_id)
    if kinds:
        conds.append(CalendarEvent.kind.in_(list(kinds)))
    events = (await db.execute(
        select(CalendarEvent).where(*conds).order_by(CalendarEvent.start_at)
    )).scalars().all()
    _skip_map = await _exception_skip_map(
        db, org_id, [ev.id for ev in events if ev.recurrence])
    # Reminder offsets + attendees per event (round-trip for edit UI):
    # offsets inferred from unsent reminder rows relative to the series start.
    _ids = [ev.id for ev in events]
    _rem_by_ev: dict = {}
    _att_by_ev: dict = {}
    if _ids:
        _rems = (await db.execute(
            select(EventReminder).where(
                EventReminder.event_id.in_(_ids),
                EventReminder.sent_at.is_(None),
            )
        )).scalars().all()
        for _r in _rems:
            _rem_by_ev.setdefault(_r.event_id, []).append(_r)
        _atts = (await db.execute(
            select(EventAttendee).where(EventAttendee.event_id.in_(_ids))
        )).scalars().all()
        for _a in _atts:
            _att_by_ev.setdefault(_a.event_id, []).append(_a)
    out = []
    for ev in events:
        _rows = _rem_by_ev.get(ev.id, [])
        _offsets = sorted({int((ev.start_at - r.remind_at).total_seconds() // 60) for r in _rows})
        _channels = list(_rows[0].channels or []) if _rows else ["slack"]
        _attendees = [
            {"name": a.name or "", "email": a.email or "", "phone": a.phone or "",
             "response_status": a.response_status or "unknown"}
            for a in _att_by_ev.get(ev.id, [])
        ]
        for occ_start, occ_end in expand_recurrence(ev, ws, we, skip_starts=_skip_map.get(ev.id, ())):
            out.append({
                "event_id": ev.id, "title": ev.title, "description": ev.description or "",
                "location": ev.location or "", "meeting_url": ev.meeting_url or "",
                "start": occ_start, "end": occ_end, "kind": ev.kind,
                "calendar_name": ev.calendar_name, "all_day": bool(ev.all_day),
                "status": ev.status, "timezone": ev.timezone or _DEFAULT_TZ,
                "owner_user_id": ev.owner_user_id or "", "owner_agent_id": ev.owner_agent_id or "",
                "deal_id": ev.deal_id, "source": ev.source or "manual",
                "recurrence": ev.recurrence,
                "exception_of_id": ev.exception_of_id,
                "occurrence_start": _utc_naive(ev.occurrence_start) if ev.occurrence_start else None,
                "reminder_offsets_min": _offsets or [60],
                "channels": _channels,
                "attendees": _attendees,
            })
    out.sort(key=lambda d: (d["start"], d["title"]))
    return out


# --------------------------------------------------------------------------
# Free/busy
# --------------------------------------------------------------------------

async def _busy_detailed(db, org_id, start, end, *, owner_user_id=None):
    ws = _utc_naive(start)
    we = _utc_naive(end)
    conds = [
        CalendarEvent.org_id == org_id,
        CalendarEvent.status == "confirmed",
        CalendarEvent.kind.in_(BUSY_KINDS),
        CalendarEvent.start_at < we,
        or_(CalendarEvent.end_at > ws, CalendarEvent.recurrence.is_not(None)),
    ]
    if owner_user_id is not None:
        conds.append(CalendarEvent.owner_user_id == owner_user_id)
    events = (await db.execute(
        select(CalendarEvent).where(*conds).order_by(CalendarEvent.start_at)
    )).scalars().all()
    _skip_map = await _exception_skip_map(
        db, org_id, [ev.id for ev in events if ev.recurrence])
    out = []
    for ev in events:
        for occ_start, occ_end in expand_recurrence(ev, ws, we, skip_starts=_skip_map.get(ev.id, ())):
            out.append({
                "title": ev.title, "start": occ_start, "end": occ_end,
                "source": "event", "source_id": ev.id, "kind": ev.kind,
            })
    tconds = [
        PersonalTask.org_id == org_id,
        PersonalTask.status == "open",
        PersonalTask.block_start.is_not(None),
        PersonalTask.block_end.is_not(None),
        PersonalTask.block_start < we,
        PersonalTask.block_end > ws,
    ]
    if owner_user_id is not None:
        tconds.append(PersonalTask.owner_user_id == owner_user_id)
    tasks = (await db.execute(
        select(PersonalTask).where(*tconds).order_by(PersonalTask.block_start)
    )).scalars().all()
    for t in tasks:
        if t.block_end > t.block_start:
            out.append({
                "title": t.title, "start": _utc_naive(t.block_start),
                "end": _utc_naive(t.block_end), "source": "task",
                "source_id": t.id, "kind": "task_block",
            })
    out.sort(key=lambda d: (d["start"], d["title"]))
    return out


async def busy_ranges(db: AsyncSession, org_id, start, end, *, owner_user_id=None) -> list[tuple]:
    detailed = await _busy_detailed(db, org_id, start, end, owner_user_id=owner_user_id)
    return [(d["start"], d["end"], d["title"]) for d in detailed]


def free_gaps(start, end, busy, *, work_start="08:00", work_end="18:00", tz_name=_DEFAULT_TZ):
    """Gaps within [start,end] clipped to the daily work window in tz_name.

    busy: iterable of (start, end[, label]) naive/aware UTC tuples (or dicts
    with start/end/title keys). Returns naive-UTC (start, end) gaps.
    """
    ws = _utc_naive(start)
    we = _utc_naive(end)
    if we <= ws:
        return []
    tz = _tz(tz_name)
    ws_t = _tz(tz_name)
    local_start = ws.replace(tzinfo=timezone.utc).astimezone(ws_t)
    local_end = we.replace(tzinfo=timezone.utc).astimezone(tz)
    busy_norm = []
    for item in busy or ():
        if isinstance(item, dict):
            b_s, b_e = _utc_naive(item.get("start")), _utc_naive(item.get("end"))
        else:
            b_s, b_e = _utc_naive(item[0]), _utc_naive(item[1])
        if b_s is not None and b_e is not None and b_e > b_s:
            busy_norm.append((b_s, b_e))
    busy_norm.sort()
    w_start_t = _parse_hm(work_start)
    w_end_t = _parse_hm(work_end)
    gaps = []
    day = local_start.date()
    last_day = local_end.date()
    while day <= last_day:
        win_s = _from_local(datetime.combine(day, w_start_t), tz_name)
        win_e = _from_local(datetime.combine(day, w_end_t), tz_name)
        lo = max(win_s, ws)
        hi = min(win_e, we)
        if hi > lo:
            cursor = lo
            for b_s, b_e in busy_norm:
                if b_e <= lo or b_s >= hi:
                    continue
                s = max(b_s, lo)
                e = min(b_e, hi)
                if s > cursor:
                    gaps.append((cursor, s))
                cursor = max(cursor, e)
            if hi > cursor:
                gaps.append((cursor, hi))
        day += timedelta(days=1)
    return gaps


async def is_free(db: AsyncSession, org_id, start, end, *, owner_user_id=None,
                  buffer_before_min=0, buffer_after_min=0) -> dict:
    """Hard conflicts block; buffer-only overlaps are soft (free stays True).

    `conflicts` lists hard conflicts only.
    """
    s = _utc_naive(start)
    e = _utc_naive(end)
    exp_s = s - timedelta(minutes=int(buffer_before_min or 0))
    exp_e = e + timedelta(minutes=int(buffer_after_min or 0))
    detailed = await _busy_detailed(db, org_id, exp_s, exp_e, owner_user_id=owner_user_id)
    hard = []
    soft = False
    for d in detailed:
        if _overlaps(d["start"], d["end"], s, e):
            hard.append({
                "title": d["title"], "start": d["start"], "end": d["end"],
                "source": d["source"], "source_id": d["source_id"],
            })
        elif _overlaps(d["start"], d["end"], exp_s, exp_e):
            soft = True
    return {"free": not hard, "conflicts": hard, "soft_buffer_conflict": bool(soft)}


def _free_against(busy, s, e):
    return not any(_overlaps(b["start"], b["end"], s, e) for b in busy)


async def next_free_slots(db: AsyncSession, org_id, duration_min, from_dt, *,
                          owner_user_id=None, count=3, search_days=14,
                          tz_name=_DEFAULT_TZ, respect_work_hours=True) -> list[datetime]:
    start_from = _utc_naive(from_dt)
    horizon = start_from + timedelta(days=int(search_days))
    busy = await _busy_detailed(db, org_id, start_from, horizon + timedelta(days=1),
                                 owner_user_id=owner_user_id)
    dur = timedelta(minutes=int(duration_min))
    tz = _tz(tz_name)
    out = []
    if respect_work_hours:
        day = start_from.replace(tzinfo=timezone.utc).astimezone(tz).date()
        for _i in range(int(search_days) + 2):
            win_s = _from_local(datetime.combine(day, time(8, 0)), tz_name)
            win_e = _from_local(datetime.combine(day, time(18, 0)), tz_name)
            cand = win_s
            if cand < start_from:
                cand = win_s
                while cand < start_from and cand + dur <= win_e:
                    cand += timedelta(minutes=15)
            while cand + dur <= win_e and cand <= horizon:
                if cand >= start_from and _free_against(busy, cand, cand + dur):
                    out.append(cand)
                    if len(out) >= count:
                        return out
                cand += timedelta(minutes=15)
            day += timedelta(days=1)
    else:
        cand = start_from
        # ceil to 15-min grid (UTC)
        rem = (cand.minute % 15) * 60 + cand.second
        if rem:
            cand = cand + timedelta(minutes=15 - (cand.minute % 15), seconds=-cand.second)
        while cand + dur <= horizon + timedelta(days=1) and len(out) < count:
            if _free_against(busy, cand, cand + dur):
                out.append(cand)
            cand += timedelta(minutes=15)
    return out


async def slots_for_event_type(db: AsyncSession, event_type, day_date) -> list[datetime]:
    """Naive-UTC slot starts for one local day, honoring working_hours/buffers/notice."""
    if isinstance(day_date, datetime):
        day = day_date.date()
    else:
        day = day_date
    tz_name = _get(event_type, "timezone") or _DEFAULT_TZ
    hours = _get(event_type, "working_hours") or {}
    weekday = day.weekday()
    wh = None
    if hours:
        wh = hours.get(weekday, hours.get(str(weekday)))
        if wh is None:
            return []
    else:
        if weekday >= 5:
            return []
        wh = ["08:00", "18:00"]
    win_s = _from_local(datetime.combine(day, _parse_hm(wh[0])), tz_name)
    win_e = _from_local(datetime.combine(day, _parse_hm(wh[1])), tz_name)
    now = _now()
    earliest = now + timedelta(minutes=int(_get(event_type, "min_notice_min", 60) or 0))
    latest = now + timedelta(days=int(_get(event_type, "max_advance_days", 30) or 0))
    buf_b = timedelta(minutes=int(_get(event_type, "buffer_before_min", 0) or 0))
    buf_a = timedelta(minutes=int(_get(event_type, "buffer_after_min", 0) or 0))
    dur = timedelta(minutes=int(_get(event_type, "duration_min", 30) or 30))
    interval = timedelta(minutes=int(_get(event_type, "slot_interval_min", 15) or 15))
    org_id = _get(event_type, "org_id")
    owner = _get(event_type, "owner_user_id") or None
    busy = await _busy_detailed(db, org_id, win_s - buf_b - timedelta(days=1),
                                win_e + buf_a + timedelta(days=1), owner_user_id=owner)
    # Pending PA-routed meeting requests reserve their slot: a second
    # client must not be offered a slot already requested (Cal-style).
    try:
        from aios.db.models import ScheduleRequest as _SR

        _pends = (await db.execute(select(_SR).where(
            _SR.org_id == org_id,
            _SR.status.in_(["proposed", "pending", "countered"]),
            _SR.proposed_start < win_e + buf_a,
            _SR.proposed_end > win_s - buf_b,
        ))).scalars().all()
        for _r in _pends:
            if not (_r.extra_data or {}).get("meeting"):
                continue
            if owner is not None and str(_r.owner_user_id or "") != str(owner):
                continue
            _rs = _r.proposed_start
            _re = _r.proposed_end or (_rs + timedelta(minutes=int(_r.duration_min or 30)))
            if _rs and _re:
                busy.append({"title": "Pedido pendente", "start": _rs, "end": _re,
                             "source": "request", "source_id": _r.id, "kind": "meeting"})
    except Exception:
        logger.debug("pending-request busy lookup failed", exc_info=True)
    out = []
    cand = win_s
    while cand + dur <= win_e:
        if earliest <= cand <= latest:
            if _free_against(busy, cand - buf_b, cand + dur + buf_a):
                out.append(cand)
        cand += interval
    return out


# --------------------------------------------------------------------------
# Personal tasks
# --------------------------------------------------------------------------

def _norm_block(block_start, block_end):
    bs = _utc_naive(block_start) if block_start is not None else None
    be = _utc_naive(block_end) if block_end is not None else None
    if bs is not None and be is not None and not be > bs:
        raise ValueError("block_end must be after block_start")
    return bs, be


async def create_task(db: AsyncSession, org_id, *, title, owner_user_id="",
                      due_at=None, remind_at=None, notes="", priority=3,
                      block_start=None, block_end=None, source="assistant",
                      deal_id=None, event_id=None, requested_by_agent_id="") -> PersonalTask:
    if not str(title or "").strip():
        raise ValueError("missing: title")
    bs, be = _norm_block(block_start, block_end)
    task = PersonalTask(
        org_id=org_id, owner_user_id=owner_user_id or "", title=str(title).strip(),
        notes=notes or "", due_at=_utc_naive(due_at), remind_at=_utc_naive(remind_at),
        remind_sent_at=None, status="open", priority=int(priority),
        block_start=bs, block_end=be, source=source or "assistant",
        deal_id=deal_id, event_id=event_id,
        requested_by_agent_id=requested_by_agent_id or "", extra_data={},
    )
    db.add(task)
    await db.flush()
    return task


async def list_tasks(db: AsyncSession, org_id, *, owner_user_id=None, status="open",
                     due_before=None, due_after=None, limit=100) -> list[PersonalTask]:
    conds = [PersonalTask.org_id == org_id]
    if owner_user_id is not None:
        conds.append(PersonalTask.owner_user_id == owner_user_id)
    if status is not None:
        conds.append(PersonalTask.status == status)
    if due_before is not None:
        conds.extend([PersonalTask.due_at.is_not(None), PersonalTask.due_at <= _utc_naive(due_before)])
    if due_after is not None:
        conds.extend([PersonalTask.due_at.is_not(None), PersonalTask.due_at >= _utc_naive(due_after)])
    rows = (await db.execute(
        select(PersonalTask).where(*conds)
        .order_by(PersonalTask.due_at.is_(None), PersonalTask.due_at)
        .limit(int(limit))
    )).scalars().all()
    return list(rows)


async def get_task(db: AsyncSession, org_id, task_id) -> PersonalTask | None:
    res = await db.execute(select(PersonalTask).where(
        PersonalTask.id == task_id, PersonalTask.org_id == org_id))
    return res.scalars().first()


_TASK_UPDATE_FIELDS = {
    "title", "notes", "due_at", "remind_at", "priority", "status",
    "block_start", "block_end", "deal_id", "event_id",
    "requested_by_agent_id", "owner_user_id", "extra_data",
}
_TASK_DT_FIELDS = {"due_at", "remind_at", "block_start", "block_end"}


async def update_task(db: AsyncSession, org_id, task_id, **fields) -> PersonalTask:
    task = await get_task(db, org_id, task_id)
    if task is None:
        raise ValueError(f"task not found: {task_id}")
    for key, value in fields.items():
        if key not in _TASK_UPDATE_FIELDS:
            raise ValueError(f"field not updatable: {key}")
        if key in _TASK_DT_FIELDS and value is not None:
            value = _utc_naive(value)
        if key == "title" and not str(value or "").strip():
            raise ValueError("missing: title")
        setattr(task, key, value)
    _norm_block(task.block_start, task.block_end)
    await db.flush()
    return task


async def complete_task(db: AsyncSession, org_id, task_id) -> PersonalTask:
    task = await get_task(db, org_id, task_id)
    if task is None:
        raise ValueError(f"task not found: {task_id}")
    task.status = "done"
    await db.flush()
    return task


async def snooze_task(db: AsyncSession, org_id, task_id, new_remind_at, new_due_at=None) -> PersonalTask:
    task = await get_task(db, org_id, task_id)
    if task is None:
        raise ValueError(f"task not found: {task_id}")
    task.remind_at = _utc_naive(new_remind_at)
    task.remind_sent_at = None
    if new_due_at is not None:
        task.due_at = _utc_naive(new_due_at)
    if task.status in ("done", "dropped"):
        task.status = "open"
    await db.flush()
    return task


def _task_dict(t):
    return {
        "task_id": t.id, "id": t.id, "title": t.title, "notes": t.notes or "",
        "due_at": t.due_at, "remind_at": t.remind_at, "status": t.status,
        "priority": t.priority, "block_start": t.block_start, "block_end": t.block_end,
        "owner_user_id": t.owner_user_id or "", "source": t.source or "",
        "deal_id": t.deal_id, "event_id": t.event_id,
    }


# --------------------------------------------------------------------------
# Event types
# --------------------------------------------------------------------------

async def create_event_type(db: AsyncSession, org_id, *, slug, title,
                            owner_user_id="", owner_agent_id="", duration_min=30,
                            slot_interval_min=15, buffer_before_min=0, buffer_after_min=0,
                            min_notice_min=60, max_advance_days=30,
                            timezone=_DEFAULT_TZ, working_hours=None,
                            location="", meeting_url="", description="",
                            enabled=True) -> ScheduleEventType:
    if not str(slug or "").strip():
        raise ValueError("missing: slug")
    if not str(title or "").strip():
        raise ValueError("missing: title")
    existing = await get_event_type(db, org_id, str(slug).strip())
    if existing is not None:
        raise ValueError(f"slug taken: {slug}")
    # Public booking slugs resolve globally (/book/{slug}); a slug used by
    # another org would shadow this one (first-row-wins), so enforce global
    # uniqueness at creation.
    slug_norm = str(slug).strip()
    taken = (await db.execute(
        select(ScheduleEventType.id).where(ScheduleEventType.slug == slug_norm)
    )).scalars().first()
    if taken is not None:
        raise ValueError(f"slug taken globally: {slug} (public booking slug must be unique across orgs)")
    et = ScheduleEventType(
        org_id=org_id, owner_user_id=owner_user_id or "", owner_agent_id=owner_agent_id or "",
        slug=str(slug).strip(), title=str(title).strip(), description=description or "",
        duration_min=int(duration_min), slot_interval_min=int(slot_interval_min),
        buffer_before_min=int(buffer_before_min), buffer_after_min=int(buffer_after_min),
        min_notice_min=int(min_notice_min), max_advance_days=int(max_advance_days),
        timezone=timezone or _DEFAULT_TZ, working_hours=working_hours or {},
        location=location or "", meeting_url=meeting_url or "",
        enabled=bool(enabled), extra_data={},
    )
    db.add(et)
    await db.flush()
    return et


async def get_event_type(db: AsyncSession, org_id, slug_or_id, *, enabled_only=False) -> ScheduleEventType | None:
    conds = [
        ScheduleEventType.org_id == org_id,
        or_(ScheduleEventType.id == slug_or_id, ScheduleEventType.slug == slug_or_id),
    ]
    if enabled_only:
        conds.append(ScheduleEventType.enabled.is_(True))
    res = await db.execute(select(ScheduleEventType).where(*conds))
    return res.scalars().first()


async def list_event_types(db: AsyncSession, org_id, *, enabled_only=True) -> list[ScheduleEventType]:
    conds = [ScheduleEventType.org_id == org_id]
    if enabled_only:
        conds.append(ScheduleEventType.enabled.is_(True))
    rows = (await db.execute(
        select(ScheduleEventType).where(*conds).order_by(ScheduleEventType.slug)
    )).scalars().all()
    return list(rows)


# --------------------------------------------------------------------------
# Schedule requests (agent -> owner)
# --------------------------------------------------------------------------

def _tomorrow_9am_utc(tz_name=_DEFAULT_TZ):
    tz = _tz(tz_name)
    local_today = _now().replace(tzinfo=timezone.utc).astimezone(tz).date()
    return _from_local(datetime.combine(local_today + timedelta(days=1), time(9, 0)), tz_name)


async def create_schedule_request(db: AsyncSession, org_id, *, owner_user_id,
                                  requesting_agent_id="", requesting_team_id="",
                                  reason, decision_needed, materials="",
                                  duration_min=30, urgency="normal",
                                  deadline_at=None, proposed_start=None,
                                  extra_data=None) -> ScheduleRequest:
    missing = []
    if not str(reason or "").strip():
        missing.append("reason")
    if not str(decision_needed or "").strip():
        missing.append("decision_needed")
    if missing:
        raise ValueError(f"missing: {', '.join(missing)}")
    if not owner_user_id:
        raise ValueError("missing: owner_user_id")
    dur = int(duration_min or 0)
    if not 1 <= dur <= 480:
        raise ValueError("duration_min must be between 1 and 480")
    now = _now()
    deadline = _utc_naive(deadline_at) if deadline_at is not None else None
    pinned = _utc_naive(proposed_start) if proposed_start is not None else None
    if pinned is not None:
        proposed_start = pinned
    else:
        slots = await next_free_slots(db, org_id, dur, now, owner_user_id=owner_user_id, count=1)
        if slots:
            proposed_start = slots[0]
        elif deadline is not None:
            proposed_start = deadline
        else:
            proposed_start = _tomorrow_9am_utc()
    proposed_end = proposed_start + timedelta(minutes=dur)
    horizon = now + timedelta(hours=4 if urgency == "blocker" else 24)
    expires_at = min(deadline, horizon) if deadline is not None else horizon
    req = ScheduleRequest(
        org_id=org_id, owner_user_id=owner_user_id,
        requesting_agent_id=requesting_agent_id or "",
        requesting_team_id=requesting_team_id or "",
        reason=str(reason).strip(), decision_needed=str(decision_needed).strip(),
        materials=materials or "", duration_min=dur, urgency=urgency or "normal",
        status="proposed", proposed_start=proposed_start, proposed_end=proposed_end,
        counter_count=0, event_id=None, deadline_at=deadline,
        expires_at=expires_at, decided_at=None, decision_note="",
        extra_data=dict(extra_data or {}),
    )
    db.add(req)
    await db.flush()
    return req


def _request_dict(r):
    return {
        "request_id": r.id, "id": r.id, "owner_user_id": r.owner_user_id,
        "requesting_agent_id": r.requesting_agent_id or "",
        "reason": r.reason, "decision_needed": r.decision_needed,
        "materials": r.materials or "", "duration_min": r.duration_min,
        "urgency": r.urgency, "status": r.status,
        "proposed_start": r.proposed_start, "proposed_end": r.proposed_end,
        "counter_count": r.counter_count, "event_id": r.event_id,
        "deadline_at": r.deadline_at, "expires_at": r.expires_at,
        "decision_note": r.decision_note or "",
    }


async def _get_request(db, org_id, request_id):
    res = await db.execute(select(ScheduleRequest).where(
        ScheduleRequest.id == request_id, ScheduleRequest.org_id == org_id))
    return res.scalars().first()


async def decide_schedule_request(db: AsyncSession, org_id, request_id, *, decision,
                                  note="", new_start=None, owner_user_id=None):
    """Returns the ScheduleRequest in all outcomes (event linked via event_id on accept)."""
    req = await _get_request(db, org_id, request_id)
    if req is None:
        raise ValueError(f"schedule request not found: {request_id}")
    dec = str(decision or "").strip().lower()
    dec = {"accepted": "accept", "declined": "decline", "countered": "counter"}.get(dec, dec)
    if dec not in ("accept", "decline", "counter"):
        raise ValueError(f"invalid decision: {decision}")
    if req.status not in ("proposed", "countered"):
        raise ValueError(f"invalid transition: status={req.status}, decision={dec}")
    now = _now()
    dur = timedelta(minutes=int(req.duration_min))
    if dec == "decline":
        req.status = "declined"
        req.decision_note = note or ""
        req.decided_at = now
        await db.flush()
        return req
    if dec == "counter":
        if int(req.counter_count or 0) >= 1:
            raise ValueError("counter limit reached")
        if new_start is None:
            raise ValueError("missing: new_start")
        start = _utc_naive(new_start)
        end = start + dur
        check = await is_free(db, org_id, start, end, owner_user_id=req.owner_user_id)
        if not check["free"]:
            alts = await next_free_slots(db, org_id, req.duration_min, now,
                                         owner_user_id=req.owner_user_id, count=3)
            alt_txt = ", ".join(a.isoformat() for a in alts) or "none in next 14 days"
            raise ValueError(f"slot taken: {check['conflicts']}; alternatives: {alt_txt}")
        req.proposed_start = start
        req.proposed_end = end
        req.counter_count = int(req.counter_count or 0) + 1
        req.status = "countered"
        req.decision_note = note or ""
        await db.flush()
        return req
    # accept
    start = _utc_naive(new_start) if new_start is not None else req.proposed_start
    if start is None:
        raise ValueError("missing: proposed_start")
    end = start + dur
    check = await is_free(db, org_id, start, end, owner_user_id=req.owner_user_id)
    if not check["free"]:
        alts = await next_free_slots(db, org_id, req.duration_min, now,
                                     owner_user_id=req.owner_user_id, count=3)
        titles = ", ".join(c["title"] for c in check["conflicts"])
        alt_txt = ", ".join(a.isoformat() for a in alts) or "none in next 14 days"
        raise ValueError(f"slot taken: {titles}; alternatives: {alt_txt}")
    title = (str(req.decision_needed or "").strip() or str(req.reason or "").strip())[:120]
    description = "\n\n".join(
        p for p in [req.reason or "", req.materials or ""] if p)
    event = await create_event(
        db, org_id, title=title, start_at=start, end_at=end,
        owner_user_id=req.owner_user_id, owner_agent_id=req.requesting_agent_id or "",
        kind="meeting", description=description, source="agent_request",
        created_by=owner_user_id or req.owner_user_id,
        reminder_offsets_min=(), channels=(),
    )
    # Meeting-type requests (client video meeting via PA flow) get an AIOS
    # Meet link on the event. Best-effort: unconfigured LiveKit must never
    # block the owner's accept.
    extra = dict(req.extra_data or {})
    if extra.get("meeting"):
        try:
            from aios.core.meet import create_link_for_event

            url, _room, _prov = await create_link_for_event(
                db, org_id, title=title, event_id=event.id, end_at=end)
            if url:
                extra["meeting_url"] = url
        except Exception:
            pass
    req.extra_data = extra
    req.status = "accepted"
    req.decision_note = note or ""
    req.decided_at = now
    req.proposed_start = start
    req.proposed_end = end
    req.event_id = event.id
    await db.flush()
    return req


async def list_schedule_requests(db: AsyncSession, org_id, *, owner_user_id=None,
                                 status=None, limit=50) -> list[ScheduleRequest]:
    conds = [ScheduleRequest.org_id == org_id]
    if owner_user_id is not None:
        conds.append(ScheduleRequest.owner_user_id == owner_user_id)
    if status is not None:
        conds.append(ScheduleRequest.status == status)
    rows = (await db.execute(
        select(ScheduleRequest).where(*conds)
        .order_by(ScheduleRequest.created_at.desc()).limit(int(limit))
    )).scalars().all()
    return list(rows)


async def expire_schedule_requests(db: AsyncSession, org_id=None, now=None) -> int:
    at = _utc_naive(now) if now is not None else _now()
    conds = [
        ScheduleRequest.status.in_(("proposed", "countered")),
        ScheduleRequest.expires_at.is_not(None),
        ScheduleRequest.expires_at <= at,
    ]
    if org_id is not None:
        conds.append(ScheduleRequest.org_id == org_id)
    rows = (await db.execute(
        select(ScheduleRequest).where(*conds)
    )).scalars().all()
    for r in rows:
        r.status = "expired"
    await db.flush()
    return len(rows)


# --------------------------------------------------------------------------
# Reminders due / marking
# --------------------------------------------------------------------------

async def due_reminders(db: AsyncSession, org_id, now) -> dict:
    at = _utc_naive(now)
    ev_rows = (await db.execute(
        select(EventReminder, CalendarEvent)
        .join(CalendarEvent, CalendarEvent.id == EventReminder.event_id)
        .where(
            EventReminder.org_id == org_id,
            EventReminder.sent_at.is_(None),
            EventReminder.remind_at <= at,
            CalendarEvent.status == "confirmed",
        ).order_by(EventReminder.remind_at)
    )).all()
    trows = (await db.execute(
        select(PersonalTask).where(
            PersonalTask.org_id == org_id,
            PersonalTask.status == "open",
            PersonalTask.remind_at.is_not(None),
            PersonalTask.remind_at <= at,
            PersonalTask.remind_sent_at.is_(None),
        ).order_by(PersonalTask.remind_at)
    )).scalars().all()
    return {
        "events": [(r, e) for r, e in ev_rows],
        "tasks": list(trows),
    }


async def mark_event_reminder_sent(db: AsyncSession, reminder_id) -> bool:
    res = await db.execute(select(EventReminder).where(EventReminder.id == reminder_id))
    row = res.scalars().first()
    if row is None:
        return False
    row.sent_at = _now()
    await db.flush()
    return True


async def mark_task_reminded(db: AsyncSession, task_id, now) -> bool:
    res = await db.execute(select(PersonalTask).where(PersonalTask.id == task_id))
    row = res.scalars().first()
    if row is None:
        return False
    row.remind_sent_at = _utc_naive(now)
    await db.flush()
    return True


# --------------------------------------------------------------------------
# Agenda
# --------------------------------------------------------------------------

async def agenda_day(db: AsyncSession, org_id, owner_user_id, day, *, tz_name=_DEFAULT_TZ) -> dict:
    if isinstance(day, datetime):
        d = day.date()
    else:
        d = day
    win_s = _from_local(datetime.combine(d, time(0, 0)), tz_name)
    win_e = _from_local(datetime.combine(d + timedelta(days=1), time(0, 0)), tz_name)
    occ = await list_events(db, org_id, win_s, win_e, owner_user_id=owner_user_id)
    events = [o for o in occ if o["kind"] != "unavailable"]
    unavailable = [o for o in occ if o["kind"] == "unavailable"]
    tasks = await list_tasks(db, org_id, owner_user_id=owner_user_id, status="open", limit=500)
    tasks_due = [
        _task_dict(t) for t in tasks
        if t.due_at is not None and win_s <= _utc_naive(t.due_at) < win_e
    ]
    task_blocks = [
        _task_dict(t) for t in tasks
        if t.block_start is not None and t.block_end is not None
        and _overlaps(_utc_naive(t.block_start), _utc_naive(t.block_end), win_s, win_e)
    ]
    reqs = await list_schedule_requests(db, org_id, owner_user_id=owner_user_id, limit=500)
    pending = [
        _request_dict(r) for r in reqs
        if r.status in ("proposed", "countered")
        and r.proposed_start is not None
        and r.proposed_end is not None
        and _overlaps(_utc_naive(r.proposed_start), _utc_naive(r.proposed_end), win_s, win_e)
    ]
    busy = await busy_ranges(db, org_id, win_s, win_e, owner_user_id=owner_user_id)
    gaps = free_gaps(win_s, win_e, busy, tz_name=tz_name)
    return {
        "date": d.isoformat(),
        "events": events,
        "unavailable": unavailable,
        "tasks_due": tasks_due,
        "task_blocks": task_blocks,
        "pending_requests": pending,
        "free_gaps": gaps,
    }
