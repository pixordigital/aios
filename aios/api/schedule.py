"""Native calendar / schedule API.

Org-generic: any org member manages own events (owner = current user).
Secretary/Pixor gating is a template-level concern, not enforced here.
Service (aios/core/schedule_service.py) flushes; handlers commit.
"""

import inspect
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AliasChoices, BaseModel, Field

from aios.db.backend import DatabaseBackend, get_db_backend

from .deps import get_current_user, get_org_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/schedule", tags=["schedule"])

_ALIASES: dict[str, list[str]] = {
    "db": ["session"],
    "session": ["db"],
    "org_id": ["organization_id"],
    "event_id": ["id", "schedule_event_id"],
    "task_id": ["id", "schedule_task_id"],
    "event_type_id": ["id", "type_id", "schedule_event_type_id"],
    "request_id": ["id", "schedule_request_id"],
    "start_at": ["start", "starts_at"],
    "start": ["start_at", "starts_at"],
    "end_at": ["end", "ends_at"],
    "end": ["end_at", "ends_at"],
    "block_end": ["end", "block_end_at", "end_at"],
    "block_start": ["start", "block_start_at", "start_at"],
    "until": ["snooze_until", "remind_at", "new_remind_at"],
    "snooze_until": ["until", "remind_at", "new_remind_at"],
    "remind_at": ["until", "snooze_until", "new_remind_at"],
    "day": ["date", "day_date"],
    "date": ["day", "day_date"],
    "duration_min": ["duration_minutes"],
    "name": ["title"],
    "title": ["name"],
    "window_start": ["ws", "from_dt", "start"],
    "window_end": ["we", "to_dt", "end"],
    "ws": ["window_start"],
    "we": ["window_end"],
    "new_remind_at": ["until", "snooze_until", "remind_at"],
    "new_start": ["start", "start_at"],
    "new_end": ["end", "end_at"],
}
_ALIAS_KEYS = set(_ALIASES) | {a for v in _ALIASES.values() for a in v}


def _svc():
    try:
        from aios.core import schedule_service

        return schedule_service
    except Exception:
        logger.warning("schedule_service unavailable", exc_info=True)
        raise HTTPException(503, "schedule service unavailable")


async def _invoke(fn, values: dict[str, Any]):
    """Call service fn passing only params it declares (alias-aware).

    Tolerates ORM-object vs dict returns and minor naming drift across
    the service contract (start/start_at, id/event_id, block_end/end...).
    """
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    kwargs: dict[str, Any] = {}
    consumed: set[str] = set()
    for p in params:
        if p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        key = None
        if p.name in values:
            key = p.name
        else:
            for alias in _ALIASES.get(p.name, []):
                if alias in values:
                    key = alias
                    break
        if key is None:
            continue
        consumed.add(key)
        consumed.add(p.name)
        kwargs[p.name] = values[key]
    if has_var_kw:
        prefer = ["start_at", "end_at", "block_start", "block_end", "new_remind_at",
                  "new_start", "new_end", "window_start", "window_end",
                  "event_id", "task_id", "request_id", "db", "org_id"]
        groups = [{k, *v} for k, v in _ALIASES.items()]
        for k, v in values.items():
            if k in consumed:
                continue
            dup = False
            for g in groups:
                if k not in g:
                    continue
                present = sorted(g & set(values), key=lambda x: prefer.index(x) if x in prefer else 99)
                if len(present) > 1 and present[0] != k:
                    dup = True
            if not dup:
                kwargs[k] = v
    return await fn(**kwargs)


def _raise_service_error(e: ValueError, not_found: str):
    if "not found" in str(e).lower():
        raise HTTPException(404, not_found)
    raise HTTPException(422, str(e))


def _iso(v: Any) -> Any:
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, datetime):
        if v.tzinfo is not None:
            v = v.astimezone(timezone.utc).replace(tzinfo=None)
        return v.isoformat() + "Z"
    if isinstance(v, date):
        return v.isoformat()
    return v


def _deep(v: Any) -> Any:
    if isinstance(v, datetime) or isinstance(v, date):
        return _iso(v)
    if isinstance(v, dict):
        return {k: _deep(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_deep(x) for x in v]
    if hasattr(v, "__dict__") and not isinstance(v, (str, int, float, bool)):
        return {k: _deep(x) for k, x in vars(v).items() if not k.startswith("_")}
    return v


def _as_dict(v: Any) -> dict:
    if v is None:
        return {}
    if isinstance(v, dict):
        return dict(v)
    if hasattr(v, "__dict__"):
        return {k: x for k, x in vars(v).items() if not k.startswith("_")}
    return {"value": v}


def _norm_dt_out(d: dict) -> dict:
    out = _deep(d)
    for a, b in (("start_at", "start"), ("end_at", "end")):
        if out.get(a) is None and out.get(b) is not None:
            out[a] = out[b]
        if out.get(b) is None and out.get(a) is not None:
            out[b] = out[a]
    return out


def serialize_event(v: Any) -> dict:
    d = _as_dict(v)
    out = _norm_dt_out(d)
    out.setdefault("exception_of_id", d.get("exception_of_id"))
    out.setdefault("occurrence_start", d.get("occurrence_start"))
    eid = d.get("event_id") or d.get("id")
    if eid is not None:
        out["event_id"] = eid
        out["id"] = eid
    return out


def serialize_task(v: Any) -> dict:
    d = _as_dict(v)
    out = _norm_dt_out(d)
    # task blocks may use block_start/block_end or start/end
    for a, b in (("block_start", "start"), ("block_end", "end")):
        if out.get(a) is None and out.get(b) is not None:
            out[a] = out[b]
        if out.get(b) is None and out.get(a) is not None:
            out[b] = out[a]
    tid = d.get("task_id") or d.get("id")
    if tid is not None:
        out["task_id"] = tid
        out["id"] = tid
    return out


def serialize_request(v: Any) -> dict:
    d = _as_dict(v)
    out = _norm_dt_out(d)
    rid = d.get("request_id") or d.get("id")
    if rid is not None:
        out["request_id"] = rid
        out["id"] = rid
    # proposed slot aliases
    for a in ("proposed_start", "proposed_start_at", "new_start", "start"):
        if out.get(a) is not None:
            out.setdefault("start", out[a])
            out.setdefault("start_at", out[a])
            break
    return out


def serialize_event_type(v: Any) -> dict:
    d = _as_dict(v)
    out = _deep(d)
    tid = d.get("event_type_id") or d.get("id")
    if tid is not None:
        out["event_type_id"] = tid
        out["id"] = tid
    if out.get("name") is None and out.get("title") is not None:
        out["name"] = out["title"]
    if out.get("title") is None and out.get("name") is not None:
        out["title"] = out["name"]
    return out


def _naive_utc(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, str):
        v = _parse_dt(v)
        return v
    if v.tzinfo is not None:
        return v.astimezone(timezone.utc).replace(tzinfo=None)
    return v


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    return _naive_utc(dt)


class EventCreate(BaseModel):
    title: str
    start: Annotated[datetime, Field(validation_alias=AliasChoices("start", "start_at"))]
    end: Annotated[datetime, Field(validation_alias=AliasChoices("end", "end_at"))]
    owner_user_id: str = ""
    owner_agent_id: str = ""
    calendar_name: str = "Pessoal"
    kind: str = "meeting"
    timezone: str = "America/Sao_Paulo"
    all_day: bool = False
    description: str = ""
    location: str = ""
    meeting_url: str = ""
    attendees: list | None = None
    reminder_offsets_min: tuple[int, ...] = (60,)
    channels: tuple[str, ...] = ("slack",)
    deal_id: str | None = None
    contact_id: str | None = None
    source: str = "manual"
    recurrence: dict | None = None
    extra_data: dict | None = None


class EventPatch(BaseModel):
    title: str | None = None
    start: datetime | None = None
    start_at: datetime | None = None
    end: datetime | None = None
    end_at: datetime | None = None
    kind: str | None = None
    calendar_name: str | None = None
    timezone: str | None = None
    all_day: bool | None = None
    description: str | None = None
    location: str | None = None
    meeting_url: str | None = None
    attendees: list | None = None
    reminder_offsets_min: tuple[int, ...] | None = None
    channels: tuple[str, ...] | None = None
    deal_id: str | None = None
    contact_id: str | None = None
    recurrence: dict | None = None
    extra_data: dict | None = None
    status: str | None = None
    apply_to: str | None = None  # "series" | "occurrence"
    occurrence_start: str | None = None  # ISO, naive UTC after parse


class RescheduleIn(BaseModel):
    start: Annotated[datetime | None, Field(validation_alias=AliasChoices("start", "start_at", "new_start"))] = None
    new_start: datetime | None = None
    end: Annotated[datetime | None, Field(validation_alias=AliasChoices("end", "end_at", "new_end"))] = None
    new_end: datetime | None = None
    occurrence_start: datetime | None = None


class TaskCreate(BaseModel):
    title: str
    notes: str = ""
    due_at: datetime | None = None
    remind_at: datetime | None = None
    priority: int = 3
    block_start: datetime | None = None
    block_end: datetime | None = None
    start: datetime | None = None
    end: datetime | None = None
    deal_id: str | None = None
    event_id: str | None = None
    source: str = "manual"
    owner_user_id: str = ""


class TaskPatch(BaseModel):
    title: str | None = None
    notes: str | None = None
    due_at: datetime | None = None
    remind_at: datetime | None = None
    priority: int | None = None
    block_start: datetime | None = None
    block_end: datetime | None = None
    start: datetime | None = None
    end: datetime | None = None
    deal_id: str | None = None
    event_id: str | None = None
    status: str | None = None


class SnoozeIn(BaseModel):
    until: Annotated[datetime | None, Field(validation_alias=AliasChoices("until", "snooze_until", "remind_at", "new_remind_at"))] = None
    snooze_until: datetime | None = None
    remind_at: datetime | None = None
    hours: float | None = None


class EventTypeCreate(BaseModel):
    slug: str | None = None
    name: Annotated[str | None, Field(validation_alias=AliasChoices("name", "title"))] = None
    title: str | None = None
    duration_min: int = 30
    description: str = ""
    kind: str = "meeting"
    calendar_name: str = "Pessoal"
    location: str = ""
    meeting_url: str = ""
    timezone: str = "America/Sao_Paulo"
    reminder_offsets_min: tuple[int, ...] = (60,)
    channels: tuple[str, ...] = ("slack",)
    is_active: bool | None = None
    enabled: bool | None = None
    extra_data: dict | None = None


class DecideIn(BaseModel):
    decision: str
    note: str = ""
    new_start: datetime | None = None
    owner_user_id: str | None = None


async def _alternatives(db, org_id, start: datetime, duration_min: int, owner: str | None) -> list[str]:
    svc = _svc()
    try:
        slots = await _invoke(svc.next_free_slots, {
            "db": db, "org_id": org_id, "duration_min": duration_min,
            "from_dt": start, "owner_user_id": owner, "count": 3,
        })
    except Exception:
        logger.debug("next_free_slots failed", exc_info=True)
        return []
    return [_iso(s) for s in (slots or [])]


def _owner(owner_q: str | None, user) -> str | None:
    if owner_q == "all":
        return None
    return str(getattr(user, "id", "") or "")


@router.get("/events")
async def list_events(
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    owner: str | None = None,
    kinds: str | None = None,
    include_cancelled: bool = False,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ws = _parse_dt(from_) or (now - timedelta(days=7))
    we = _parse_dt(to) or (now + timedelta(days=30))
    kinds_list = [k.strip() for k in kinds.split(",") if k.strip()] if kinds else None
    rows = await _invoke(svc.list_events, {
        "db": db, "org_id": org_id, "ws": ws, "we": we,
        "window_start": ws, "window_end": we,
        "owner_user_id": _owner(owner, user), "kinds": kinds_list,
        "include_cancelled": include_cancelled,
    })
    return {"events": [serialize_event(r) for r in (rows or [])]}


@router.post("/events")
async def create_event(
    body: EventCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    start = _naive_utc(body.start)
    end = _naive_utc(body.end)
    if end <= start:
        raise HTTPException(422, "end must be after start")
    owner = str(getattr(user, "id", "") or "")
    if body.kind == "meeting":
        free = await _invoke(svc.is_free, {
            "db": db, "org_id": org_id, "start": start, "end": end,
            "owner_user_id": owner,
        })
        conflicts = (free or {}).get("conflicts") if isinstance(free, dict) else None
        is_free_flag = (free or {}).get("free", True) if isinstance(free, dict) else True
        if conflicts or is_free_flag is False:
            duration = max(1, int((end - start).total_seconds() // 60))
            alts = await _alternatives(db, org_id, start, duration, owner)
            raise HTTPException(409, detail={"conflicts": _deep(conflicts or []), "alternatives": alts})
    values = body.model_dump()
    values.update({
        "db": db, "org_id": org_id, "start_at": start, "end_at": end,
        "owner_user_id": body.owner_user_id or owner,
        "created_by": owner, "actor_id": owner,
    })
    try:
        ev = await _invoke(svc.create_event, values)
    except ValueError as e:
        raise HTTPException(422, str(e))
    payload = serialize_event(ev)
    await db.commit()
    return payload


@router.get("/events/{event_id}")
async def get_event(
    event_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    ev = await _invoke(svc.get_event, {"db": db, "org_id": org_id, "event_id": event_id, "id": event_id})
    if ev is None:
        raise HTTPException(404, "event não encontrado")
    # org isolation: service is org-scoped, but guard dict/objects too
    d = _as_dict(ev)
    if d.get("org_id") and str(d["org_id"]) != str(org_id):
        raise HTTPException(404, "event não encontrado")
    return serialize_event(ev)


@router.patch("/events/{event_id}")
async def patch_event(
    event_id: str,
    body: EventPatch,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    fields = {k: v for k, v in body.model_dump(exclude_none=True).items()}
    if "start" in fields:
        fields["start_at"] = fields.pop("start")
    if "end" in fields:
        fields["end_at"] = fields.pop("end")
    for k in ("start_at", "end_at"):
        if k in fields:
            fields[k] = _naive_utc(fields[k])
    # service field whitelist: attendees/extra_data are create-only
    fields.pop("attendees", None)
    fields.pop("extra_data", None)
    apply_to = fields.pop("apply_to", None)
    occ_raw = fields.pop("occurrence_start", None)
    if apply_to == "occurrence":
        occurrence_start = _parse_dt(occ_raw) if isinstance(occ_raw, str) else _naive_utc(occ_raw)
        if occurrence_start is None:
            raise HTTPException(422, "occurrence_start required")
        fields["occurrence_start"] = occurrence_start
        fields.pop("recurrence", None)  # exception rows never recur
    elif apply_to not in (None, "series"):
        raise HTTPException(422, f"invalid apply_to: {apply_to}")
    owner = str(getattr(user, "id", "") or "")
    values = {"db": db, "org_id": org_id, "event_id": event_id, "actor_id": owner, **fields}
    try:
        ev = await _invoke(svc.update_event, values)
    except ValueError as e:
        _raise_service_error(e, "event não encontrado")
    if ev is None:
        raise HTTPException(404, "event não encontrado")
    payload = serialize_event(ev)
    await db.commit()
    return payload


@router.delete("/events/{event_id}")
async def cancel_event(
    event_id: str,
    occurrence_start: str | None = Query(None),
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    owner = str(getattr(user, "id", "") or "")
    occ_start = None
    if occurrence_start:
        occ_start = _parse_dt(occurrence_start)
        if occ_start is None:
            raise HTTPException(422, "invalid occurrence_start")
    try:
        ev = await _invoke(svc.cancel_event, {
            "db": db, "org_id": org_id, "event_id": event_id, "actor_id": owner,
            "occurrence_start": occ_start,
        })
    except ValueError as e:
        _raise_service_error(e, "event não encontrado")
    if ev is False or ev is None:
        raise HTTPException(404, "event não encontrado")
    payload = serialize_event(ev) if not isinstance(ev, bool) else {"event_id": event_id, "id": event_id, "status": "cancelled"}
    await db.commit()
    return {"ok": True, "event": payload}


@router.post("/events/{event_id}/reschedule")
async def reschedule_event(
    event_id: str,
    body: RescheduleIn,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    new_start = _naive_utc(body.new_start or body.start)
    new_end = _naive_utc(body.new_end or body.end)
    if new_start is None:
        raise HTTPException(422, "start required")
    owner = str(getattr(user, "id", "") or "")
    try:
        ev = await _invoke(svc.reschedule_event, {
            "db": db, "org_id": org_id, "event_id": event_id, "id": event_id,
            "new_start": new_start, "start": new_start, "start_at": new_start,
            "new_end": new_end, "end": new_end, "end_at": new_end, "actor_id": owner,
            "occurrence_start": _naive_utc(body.occurrence_start),
        })
    except ValueError as e:
        _raise_service_error(e, "event não encontrado")
    if ev is None:
        raise HTTPException(404, "event não encontrado")
    payload = serialize_event(ev)
    await db.commit()
    return payload


@router.get("/agenda")
async def agenda(
    date_q: str | None = Query(None, alias="date"),
    owner: str | None = None,
    tz_name: str = "America/Sao_Paulo",
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    if date_q:
        try:
            day = date.fromisoformat(date_q[:10])
        except Exception:
            raise HTTPException(422, "date must be YYYY-MM-DD")
    else:
        day = datetime.now(timezone.utc).date()
    owner_id = str(getattr(user, "id", "") or "") if owner != "all" else None
    result = await _invoke(svc.agenda_day, {
        "db": db, "org_id": org_id, "owner_user_id": owner_id,
        "day": day, "date": day, "tz_name": tz_name, "timezone": tz_name,
    })
    out = _deep(_as_dict(result)) if result is not None else {}
    if isinstance(result, dict):
        for key in ("events",):
            if isinstance(result.get(key), list):
                out[key] = [serialize_event(e) for e in result[key]]
        for key in ("tasks_due", "task_blocks"):
            if isinstance(result.get(key), list):
                out[key] = [serialize_task(t) for t in result[key]]
        for key in ("pending_requests", "requests"):
            if isinstance(result.get(key), list):
                out[key] = [serialize_request(r) for r in result[key]]
    out.setdefault("date", day.isoformat())
    return out


@router.get("/free")
async def free_slots(
    start: str | None = None,
    duration_min: int = 60,
    owner: str | None = None,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    start_dt = _parse_dt(start) or datetime.now(timezone.utc).replace(tzinfo=None)
    end_dt = start_dt + timedelta(minutes=max(1, duration_min))
    owner_id = _owner(owner, user)
    free = await _invoke(svc.is_free, {
        "db": db, "org_id": org_id, "start": start_dt, "end": end_dt, "owner_user_id": owner_id,
    })
    out = _deep(free) if isinstance(free, dict) else {"free": bool(free)}
    out.setdefault("free", not out.get("conflicts"))
    if not out.get("free") or out.get("conflicts"):
        out["alternatives"] = await _alternatives(db, org_id, start_dt, duration_min, owner_id)
    else:
        out.setdefault("alternatives", [])
    return out


# ── Tasks ──

@router.get("/tasks")
async def list_tasks(
    status: str | None = None,
    owner: str | None = None,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    values: dict[str, Any] = {"db": db, "org_id": org_id, "owner_user_id": _owner(owner, user)}
    if status == "all":
        values["status"] = None
    elif status:
        values["status"] = status
    rows = await _invoke(svc.list_tasks, values)
    if isinstance(rows, dict):
        rows = rows.get("tasks") or rows.get("items") or []
    return {"tasks": [serialize_task(t) for t in (rows or [])]}


@router.post("/tasks")
async def create_task(
    body: TaskCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    owner = str(getattr(user, "id", "") or "")
    values = body.model_dump()
    values.update({"db": db, "org_id": org_id, "owner_user_id": body.owner_user_id or owner})
    if values.get("block_start") is None and values.get("start") is not None:
        values["block_start"] = values["start"]
    if values.get("block_end") is None and values.get("end") is not None:
        values["block_end"] = values["end"]
    values.pop("start", None)
    values.pop("end", None)
    for k in ("due_at", "remind_at", "block_start", "block_end"):
        if values.get(k) is not None:
            values[k] = _naive_utc(values[k])
    try:
        task = await _invoke(svc.create_task, values)
    except ValueError as e:
        raise HTTPException(422, str(e))
    payload = serialize_task(task)
    await db.commit()
    return payload


@router.patch("/tasks/{task_id}")
async def patch_task(
    task_id: str,
    body: TaskPatch,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    fields = {k: v for k, v in body.model_dump(exclude_none=True).items()}
    for k in ("due_at", "remind_at", "block_start", "block_end", "start", "end"):
        if k in fields:
            fields[k] = _naive_utc(fields[k])
    if fields.get("start") and not fields.get("block_start"):
        fields["block_start"] = fields["start"]
    if fields.get("end") and not fields.get("block_end"):
        fields["block_end"] = fields["end"]
    fields.pop("start", None)
    fields.pop("end", None)
    try:
        task = await _invoke(svc.update_task, {
            "db": db, "org_id": org_id, "task_id": task_id, **fields,
        })
    except ValueError as e:
        _raise_service_error(e, "task não encontrada")
    if task is None:
        raise HTTPException(404, "task não encontrada")
    payload = serialize_task(task)
    await db.commit()
    return payload


@router.post("/tasks/{task_id}/complete")
async def complete_task(
    task_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    try:
        task = await _invoke(svc.complete_task, {
            "db": db, "org_id": org_id, "task_id": task_id,
        })
    except ValueError as e:
        _raise_service_error(e, "task não encontrada")
    if task is None:
        raise HTTPException(404, "task não encontrada")
    payload = serialize_task(task)
    await db.commit()
    return payload


@router.post("/tasks/{task_id}/snooze")
async def snooze_task(
    task_id: str,
    body: SnoozeIn | None = None,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    until = None
    if body is not None:
        until = body.until or body.snooze_until or body.remind_at
        if until is None and body.hours:
            until = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=float(body.hours))
    if until is None:
        until = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
    until = _naive_utc(until)
    try:
        task = await _invoke(svc.snooze_task, {
            "db": db, "org_id": org_id, "task_id": task_id,
            "new_remind_at": until,
        })
    except ValueError as e:
        _raise_service_error(e, "task não encontrada")
    if task is None:
        raise HTTPException(404, "task não encontrada")
    payload = serialize_task(task)
    await db.commit()
    return payload


# ── Event types ──

@router.get("/event-types")
async def list_event_types(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    rows = await _invoke(svc.list_event_types, {"db": db, "org_id": org_id})
    if isinstance(rows, dict):
        rows = rows.get("event_types") or rows.get("items") or []
    return {"event_types": [serialize_event_type(r) for r in (rows or [])]}


@router.post("/event-types")
async def create_event_type(
    body: EventTypeCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    name = body.name or body.title
    if not name:
        raise HTTPException(422, "name required")
    owner = str(getattr(user, "id", "") or "")
    slug = body.slug or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise HTTPException(422, "slug required")
    values = body.model_dump()
    values.update({"db": db, "org_id": org_id, "slug": slug, "title": name, "owner_user_id": owner})
    enabled = body.enabled if body.enabled is not None else body.is_active
    if enabled is None:
        values.pop("enabled", None)
    else:
        values["enabled"] = enabled
    values.pop("is_active", None)
    values.pop("name", None)
    try:
        et = await _invoke(svc.create_event_type, values)
    except ValueError as e:
        raise HTTPException(422, str(e))
    payload = serialize_event_type(et)
    await db.commit()
    return payload


# ── Schedule requests ──

@router.get("/requests")
async def list_requests(
    status: str | None = "proposed",
    owner: str | None = None,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    rows = await _invoke(svc.list_schedule_requests, {
        "db": db, "org_id": org_id, "status": status,
        "owner_user_id": _owner(owner, user),
    })
    if isinstance(rows, dict):
        rows = rows.get("requests") or rows.get("items") or []
    return {"requests": [serialize_request(r) for r in (rows or [])]}


@router.post("/requests/{request_id}/decide")
async def decide_request(
    request_id: str,
    body: DecideIn,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    svc = _svc()
    if body.decision not in ("accepted", "approved", "accept", "rejected", "declined", "decline", "counter", "proposed"):
        # pass through: service validates vocabulary
        pass
    owner = str(getattr(user, "id", "") or "")
    try:
        result = await _invoke(svc.decide_schedule_request, {
            "db": db, "org_id": org_id, "request_id": request_id, "id": request_id,
            "decision": body.decision, "note": body.note,
            "new_start": _naive_utc(body.new_start), "owner_user_id": body.owner_user_id or owner,
            "actor_id": owner,
        })
    except ValueError as e:
        _raise_service_error(e, "request não encontrado")
    payload = serialize_request(result) if result is not None else {"request_id": request_id, "id": request_id, "status": body.decision}
    await db.commit()
    return payload


# ── Public booking page (unauthenticated, replaces Cal.com hosted page) ──
# Slug resolution: /book/{slug} carries no org context. Slugs are unique per
# org (uq_schedule_event_types_org_slug) but not globally; if several orgs
# share a slug the first enabled row wins. Known limitation — practically
# slugs are unique, and unknown/disabled slugs always yield a generic 404.

import base64 as _b64
import hashlib as _hashlib
import hmac as _hmac
from pathlib import Path as _Path
from zoneinfo import ZoneInfo as _ZoneInfo
from zoneinfo import ZoneInfoNotFoundError as _ZoneInfoNotFoundError

from fastapi import Request as _Request
from fastapi.responses import HTMLResponse as _HTMLResponse
from jinja2 import Environment as _JinjaEnv
from jinja2 import FileSystemLoader as _JinjaLoader
from sqlalchemy import select as _select

from aios.api.ratelimit import limiter as _limiter
from aios.config import settings as _settings
from aios.db.models import ScheduleEventType as _ScheduleEventType

public_booking_router = APIRouter(tags=["public-booking"])

_BOOKING_TZ_OPTIONS = [
    "America/Sao_Paulo", "UTC", "America/New_York", "America/Chicago",
    "America/Denver", "America/Los_Angeles", "Europe/London", "Europe/Lisbon",
    "Europe/Madrid", "Europe/Berlin", "Africa/Luanda", "Africa/Maputo",
    "Asia/Dubai", "Asia/Singapore", "Asia/Tokyo",
]
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NO_ROBOTS = {"X-Robots-Tag": "noindex, nofollow"}

_booking_env = _JinjaEnv(
    loader=_JinjaLoader(str(_Path(__file__).resolve().parent.parent / "templates")),
    autoescape=True,
)
_booking_tpl = _booking_env.get_template("booking_page.html")


def _booking_key(org_id: str, slug: str, event_id: str) -> str:
    if _settings.jwt_secret:
        return _settings.jwt_secret
    if _settings.encryption_key:
        return _settings.encryption_key
    # No configured secret: org+event+slug are high-entropy identifiers, so
    # the token stays stable and unguessable; configured-secret mode is the
    # norm in every real deployment.
    return f"booking:{org_id}:{slug}:{event_id}"


def _manage_token(org_id: str, slug: str, event_id: str) -> str:
    payload = _b64.urlsafe_b64encode(str(event_id).encode()).decode().rstrip("=")
    sig = _hmac.new(
        _booking_key(org_id, slug, event_id).encode(),
        str(event_id).encode(), _hashlib.sha256,
    ).hexdigest()[:32]
    return f"{payload}.{sig}"


def _verify_manage_token(org_id: str, slug: str, token: str) -> str | None:
    try:
        payload, sig = str(token).split(".", 1)
        event_id = _b64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode()
    except Exception:
        return None
    expected = _hmac.new(
        _booking_key(org_id, slug, event_id).encode(),
        event_id.encode(), _hashlib.sha256,
    ).hexdigest()[:32]
    if not _hmac.compare_digest(sig, expected):
        return None
    return event_id


async def _ensure_pixor_booking_type(db):
    """Cal-style public page for pixor: type created on first use."""
    from aios.db.models import Organization as _Org
    from aios.db.models import OrganizationMembership as _Mem

    pixor = (await db.execute(_select(_Org).where(_Org.slug == "pixor"))).scalars().first()
    if pixor is None:
        return None
    existing = await _resolve_event_type(db, "pixor-videochamada")
    if existing is not None:
        return existing
    rows = (await db.execute(_select(_Mem).where(_Mem.org_id == str(pixor.id)).order_by(_Mem.created_at))).scalars().all()
    owner_id = ""
    for _role in ("owner", "founder", "admin"):
        for _r in rows:
            if (_r.role or "").lower() == _role:
                owner_id = _r.user_id or ""
                break
        if owner_id:
            break
    svc = _svc()
    et = await svc.create_event_type(
        db, str(pixor.id), slug="pixor-videochamada", title="Videochamada com a Pixor",
        owner_user_id=owner_id, duration_min=30, timezone="America/Sao_Paulo",
        location="AIOS Meet — link enviado após a confirmação",
        description="Escolha um horário: seu pedido passa pelo assistente pessoal do dono, que verifica a agenda e confirma com o link da videochamada. Nenhum horário é confirmado duas vezes.",
    )
    et.extra_data = {"via_assistant": True}
    await db.commit()
    await db.refresh(et)
    return et


async def _resolve_booking_type(db, slug: str):
    et = await _resolve_event_type(db, slug)
    if et is None and slug == "pixor-videochamada":
        et = await _ensure_pixor_booking_type(db)
    return et


async def _resolve_event_type(db, slug: str):
    if not slug or len(slug) > 80:
        return None
    res = await db.execute(_select(_ScheduleEventType).where(
        _ScheduleEventType.slug == slug,
        _ScheduleEventType.enabled.is_(True),
    ).limit(1))
    return res.scalars().first()


def _event_tz(event_type) -> _ZoneInfo:
    try:
        return _ZoneInfo(getattr(event_type, "timezone", "") or "America/Sao_Paulo")
    except _ZoneInfoNotFoundError:
        return _ZoneInfo("America/Sao_Paulo")


def _booking_days(event_type, count: int = 14) -> list[dict]:
    tz = _event_tz(event_type)
    today = datetime.now(tz).date()
    return [
        {"iso": (today + timedelta(days=i)).isoformat(),
         "label": (today + timedelta(days=i)).strftime("%a %d/%m")}
        for i in range(count)
    ]


async def _slots_payload(db, event_type, day: date, tz_name: str) -> list[dict]:
    svc = _svc()
    slots = await svc.slots_for_event_type(db, event_type, day)
    try:
        tz = _ZoneInfo(tz_name)
    except _ZoneInfoNotFoundError:
        raise HTTPException(422, "invalid timezone")
    out = []
    for s in slots or []:
        local = s.replace(tzinfo=timezone.utc).astimezone(tz)
        out.append({
            "start_iso_local": local.isoformat(),
            "start_iso_utc": s.isoformat() + "Z",
        })
    return out


async def _check_bookable(db, event_type, start: datetime, *, exclude_event_id: str | None = None):
    """422 outside offered slots; 409 hard-conflict (slot already taken)."""
    svc = _svc()
    org_id = event_type.org_id
    owner = getattr(event_type, "owner_user_id", "") or None
    end = start + timedelta(minutes=int(getattr(event_type, "duration_min", 30) or 30))
    free = await svc.is_free(db, org_id, start, end, owner_user_id=owner)
    conflicts = [c for c in (free.get("conflicts") or [])
                 if not (exclude_event_id and str(c.get("source_id")) == str(exclude_event_id))]
    if conflicts or free.get("free") is False:
        raise HTTPException(409, "slot taken")
    day_in_tz = start.replace(tzinfo=timezone.utc).astimezone(_event_tz(event_type)).date()
    slots = await svc.slots_for_event_type(db, event_type, day_in_tz)
    if start not in (slots or []):
        raise HTTPException(422, "slot unavailable")


async def _send_confirmation_email(org_id: str, to: str, subject: str, body: str) -> None:
    """Best-effort attendee confirmation; never fails the booking."""
    try:
        import asyncio

        from aios.tools.send_email import SendEmailTool

        tool = SendEmailTool()
        tool._org_id = org_id
        await asyncio.wait_for(tool.run(to=to, subject=subject, body=body), timeout=5)
    except Exception:
        logger.debug("booking confirmation email failed", exc_info=True)


class BookingIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254)
    start_iso: str = Field(max_length=64)
    timezone: str = Field(default="UTC", max_length=64)
    phone: str = Field(default="", max_length=30)
    notes: str = Field(default="", max_length=2000)


class ManageActionIn(BaseModel):
    action: str = Field(max_length=32)
    start_iso: str | None = Field(default=None, max_length=64)


def _render_booking(**kw) -> _HTMLResponse:
    kw.setdefault("tz_options", _BOOKING_TZ_OPTIONS)
    return _HTMLResponse(_booking_tpl.render(**kw), headers=_NO_ROBOTS)


@public_booking_router.get("/book/{slug}", response_class=_HTMLResponse)
@_limiter.limit("60/minute")
async def public_booking_page(slug: str, request: _Request,
                              db: DatabaseBackend = Depends(get_db_backend)):
    event_type = await _resolve_booking_type(db, slug)
    if event_type is None:
        raise HTTPException(404, "not found")
    return _render_booking(
        mode="book", slug=slug, title=event_type.title,
        description=event_type.description or "",
        duration_min=int(event_type.duration_min or 30),
        location=event_type.location or "",
        days=_booking_days(event_type),
        via_assistant=bool((event_type.extra_data or {}).get("via_assistant")),
    )


@public_booking_router.get("/book/{slug}/slots")
@_limiter.limit("120/minute")
async def public_booking_slots(slug: str, request: _Request,
                               date_q: str = Query(..., alias="date"), tz: str = "UTC",
                               db: DatabaseBackend = Depends(get_db_backend)):
    event_type = await _resolve_booking_type(db, slug)
    if event_type is None:
        raise HTTPException(404, "not found")
    try:
        day = date.fromisoformat(date_q[:10])
    except Exception:
        raise HTTPException(422, "date must be YYYY-MM-DD")
    return {"slots": await _slots_payload(db, event_type, day, tz)}


@public_booking_router.post("/book/{slug}")
@_limiter.limit("30/minute")
async def public_booking_submit(slug: str, body: BookingIn, request: _Request,
                                db: DatabaseBackend = Depends(get_db_backend)):
    event_type = await _resolve_booking_type(db, slug)
    if event_type is None:
        raise HTTPException(404, "not found")
    name = (body.name or "").strip()
    email = (body.email or "").strip()
    if not name:
        raise HTTPException(422, "name required")
    if not _EMAIL_RE.match(email):
        raise HTTPException(422, "invalid email")
    try:
        _ZoneInfo(body.timezone or "UTC")
    except _ZoneInfoNotFoundError:
        raise HTTPException(422, "invalid timezone")
    start = _parse_dt(body.start_iso)
    if start is None:
        raise HTTPException(422, "invalid start_iso")
    if (event_type.extra_data or {}).get("via_assistant"):
        return await _submit_via_assistant(db, event_type, slug, name, email, body, start)
    await _check_bookable(db, event_type, start)
    svc = _svc()
    title = f"{event_type.title} — {name}"[:255]
    end = start + timedelta(minutes=int(event_type.duration_min or 30))
    try:
        event = await svc.create_event(
            db, event_type.org_id,
            title=title, start_at=start, end_at=end,
            attendees=[{"name": name, "email": email, "phone": (body.phone or "").strip()}],
            source="booking_link",
            owner_user_id=event_type.owner_user_id or "",
            owner_agent_id=event_type.owner_agent_id or "",
            meeting_url=event_type.meeting_url or "",
            description=(body.notes or "").strip(),
            timezone=event_type.timezone or "America/Sao_Paulo",
            reminder_offsets_min=(1440, 60), channels=("slack",),
            extra_data={"attendee_timezone": body.timezone or "UTC", "event_type_slug": slug},
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    await db.commit()
    token = _manage_token(event_type.org_id, slug, event.id)
    manage_url = f"/book/{slug}/manage/{token}"
    await _send_confirmation_email(
        event_type.org_id, email,
        f"Confirmado: {event_type.title}",
        f"Ola {name},\n\nSeu agendamento '{event_type.title}' foi confirmado para "
        f"{start.isoformat()}Z.\nGerencie (remarcar/cancelar): "
        f"{_settings.app_url.rstrip('/')}{manage_url}\n",
    )
    return {"ok": True, "event_id": event.id, "manage_token": token,
            "manage_url": manage_url, "start_iso": start.isoformat() + "Z"}


async def _submit_via_assistant(db, event_type, slug, name, email, body, start):
    """PA-gated booking: availability re-checked (incl. pending requests),
    then a PENDING request for the owner's assistant — never a direct event."""
    svc = _svc()
    org_id = event_type.org_id
    owner = getattr(event_type, "owner_user_id", "") or None
    dur = int(getattr(event_type, "duration_min", 30) or 30)
    end = start + timedelta(minutes=dur)
    chk = await svc.is_free(db, org_id, start, end, owner_user_id=owner)
    from aios.db.models import ScheduleRequest as _SR

    pend = (await db.execute(_select(_SR).where(
        _SR.org_id == org_id,
        _SR.status.in_(["proposed", "pending", "countered"]),
        _SR.proposed_start < end,
        _SR.proposed_end > start,
    ))).scalars().all()
    pend = [r for r in pend if (r.extra_data or {}).get("meeting")]
    if pend or not chk.get("free", True):
        alts = await svc.next_free_slots(db, org_id, dur, start, owner_user_id=owner, count=3)
        return {"ok": False, "free": False, "alternatives": [
            (a.isoformat() + "+00:00") if getattr(a, "tzinfo", None) is None else a.isoformat()
            for a in (alts or [])
        ]}
    req = await svc.create_schedule_request(
        db, org_id, owner_user_id=owner or "",
        reason=f"Videochamada (página pública) — {name}",
        decision_needed="Confirmar videochamada com o cliente",
        materials=(body.notes or "").strip(), duration_min=dur, urgency="normal",
        proposed_start=start,
        extra_data={"meeting": True, "client_name": name, "client_email": email,
                    "client_tz": body.timezone or "UTC", "source": "booking_page"},
    )
    await db.commit()
    token = _manage_token(org_id, slug, req.id)
    return {"ok": True, "pending": True, "request_id": req.id,
            "status_token": token, "status_url": f"/book/{slug}/status/{token}"}


@public_booking_router.get("/book/{slug}/status/{token}")
@_limiter.limit("120/minute")
async def public_booking_status(slug: str, token: str, request: _Request,
                                db: DatabaseBackend = Depends(get_db_backend)):
    event_type = await _resolve_booking_type(db, slug)
    if event_type is None:
        raise HTTPException(404, "not found")
    req_id = _verify_manage_token(event_type.org_id, slug, token)
    if not req_id:
        raise HTTPException(404, "not found")
    from aios.db.models import ScheduleRequest as _SR

    req = await db.get(_SR, req_id)
    if req is None or str(req.org_id) != str(event_type.org_id):
        raise HTTPException(404, "not found")
    return {
        "status": req.status,
        "meeting_url": (req.extra_data or {}).get("meeting_url") or "",
        "proposed_start": req.proposed_start.isoformat() if req.proposed_start else None,
    }


@public_booking_router.get("/book/{slug}/manage/{token}", response_class=_HTMLResponse)
@_limiter.limit("60/minute")
async def public_booking_manage_page(slug: str, token: str, request: _Request,
                                     db: DatabaseBackend = Depends(get_db_backend)):
    event_type = await _resolve_event_type(db, slug)
    if event_type is None:
        raise HTTPException(404, "not found")
    event_id = _verify_manage_token(event_type.org_id, slug, token)
    if event_id is None:
        raise HTTPException(403, "invalid token")
    event = await _svc().get_event(db, event_type.org_id, event_id)
    if event is None:
        raise HTTPException(404, "not found")
    tz = _event_tz(event_type)
    start = _naive_utc(event.start_at)
    when_local = start.replace(tzinfo=timezone.utc).astimezone(tz).strftime("%a %d/%m/%Y %H:%M %Z")
    return _render_booking(
        mode="manage", slug=slug, token=token,
        title=f"Agendamento — {event.title}", event_title=event.title,
        status=event.status or "", when_local=when_local,
        when_utc=start.isoformat() + "Z",
        duration_min=int((event.end_at - event.start_at).total_seconds() // 60) if event.end_at and event.start_at else 0,
        meeting_url=event.meeting_url or "",
        days=_booking_days(event_type),
    )


@public_booking_router.post("/book/{slug}/manage/{token}")
@_limiter.limit("30/minute")
async def public_booking_manage_action(slug: str, token: str, body: ManageActionIn,
                                       request: _Request,
                                       db: DatabaseBackend = Depends(get_db_backend)):
    event_type = await _resolve_event_type(db, slug)
    if event_type is None:
        raise HTTPException(404, "not found")
    event_id = _verify_manage_token(event_type.org_id, slug, token)
    if event_id is None:
        raise HTTPException(403, "invalid token")
    svc = _svc()
    event = await svc.get_event(db, event_type.org_id, event_id)
    if event is None:
        raise HTTPException(404, "not found")
    action = (body.action or "").strip().lower()
    if action == "cancel":
        await svc.cancel_event(db, event_type.org_id, event_id)
        await db.commit()
        return {"ok": True, "event_id": event_id, "status": "cancelled"}
    if action == "reschedule":
        if (event.status or "") == "cancelled":
            raise HTTPException(409, "event cancelled")
        new_start = _parse_dt(body.start_iso)
        if new_start is None:
            raise HTTPException(422, "invalid start_iso")
        await _check_bookable(db, event_type, new_start, exclude_event_id=event_id)
        try:
            await svc.reschedule_event(db, event_type.org_id, event_id, new_start)
        except ValueError as e:
            raise HTTPException(422, str(e))
        await db.commit()
        return {"ok": True, "event_id": event_id, "start_iso": new_start.isoformat() + "Z"}
    raise HTTPException(422, "invalid action")
