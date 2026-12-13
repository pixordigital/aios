"""Booking-link tool backed by the native scheduling core.

Same surface the SDR agents already use (availability / book / cancel /
event_types) but slots and bookings now come from
aios.core.schedule_service — no external Cal.com service. Legacy
"internal-<deal_id>" booking uids still cancel as a no-op for
back-compat. Bookings do NOT touch the CRM (no deal/contact created).
"""

import inspect
import logging
from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.calendar import (
    _agent_of,
    _db_session,
    _first,
    _guest_label,
    _iso,
    _naive_utc,
    _notify_owner_booked,
    _org_of,
    _owner_of,
    _parse_iso,
    _svc,
)
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


class CalBookingInput(BaseModel):
    action: str = Field(description="availability | book | cancel | event_types")
    event_type_id: int | str = Field(
        default=0, description="Event type slug or id (0 = tipo padrão da org)"
    )
    start: str = Field(default="", description="ISO-8601 start (book) ou início da janela (availability)")
    end: str = Field(default="", description="ISO-8601 fim da janela (availability)")
    attendee_name: str = Field(default="", description="Nome do lead (book)")
    attendee_email: str = Field(default="", description="E-mail do lead (book)")
    attendee_timezone: str = Field(default="", description="IANA timezone do lead (book; default America/Sao_Paulo)")
    notes: str = Field(default="", description="Observações (book)")
    booking_uid: str = Field(default="", description="UID da reserva = event_id (cancel)")
    cancellation_reason: str = Field(default="", description="Motivo (cancel)")


def _etype_int(et, default: int, *names) -> int:
    try:
        return int(_first(et, *names, default=default) or default)
    except Exception:
        return default


def _serialize_type(et) -> dict:
    length = _etype_int(et, 30, "length_minutes", "length_in_minutes", "duration_min", "duration_minutes", "length")
    return {
        "id": _first(et, "id", "event_type_id", default=""),
        "slug": _first(et, "slug", default="") or "",
        "title": _first(et, "title", "name", default="") or "",
        "length_minutes": length,
        "duration_min": length,
        "timezone": _first(et, "timezone", "tz_name", "tz", default="") or "",
        "meeting_url": _first(et, "meeting_url", "location_url", "meetingUrl", default="") or "",
    }


def _default_slug() -> str:
    return "padrao"


async def _get_type(svc, db, org_id: str, key: str):
    try:
        return await svc.get_event_type(db, org_id, key)
    except Exception:
        logger.debug("get_event_type(%s) falhou", key, exc_info=True)
        return None


async def _resolve_type(svc, db, org_id: str, ref, tool):
    """Ref (slug/id/0) → event type; falls back to (creating) the org default."""
    key = "" if ref in (0, "", None) else str(ref).strip()
    et = await _get_type(svc, db, org_id, key) if key else None
    if et is None:
        et = await _get_type(svc, db, org_id, _default_slug())
    if et is None:
        want = {
            "slug": _default_slug(),
            "title": "Reunião",
            "description": "",
            "duration_min": 30,
            "slot_interval_min": 15,
            "buffer_before_min": 0,
            "buffer_after_min": 0,
            "min_notice_min": 60,
            "max_advance_days": 30,
            "timezone": "America/Sao_Paulo",
            "owner_user_id": _owner_of(tool),
            "owner_agent_id": _agent_of(tool),
            "location": "",
            "meeting_url": "",
            "enabled": True,
        }
        params = inspect.signature(svc.create_event_type).parameters
        if not any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            want = {k: v for k, v in want.items() if k in params}
        et = await svc.create_event_type(db, org_id, **want)
    return et


async def _day_slots(svc, db, et, day) -> list[datetime]:
    out = []
    for s in (await svc.slots_for_event_type(db, et, day)) or []:
        if isinstance(s, datetime):
            out.append(_naive_utc(s))
        elif isinstance(s, str) and s:
            try:
                out.append(_naive_utc(_parse_iso(s)))
            except Exception:
                continue
    return sorted(out)


class CalBookingTool(BaseTool):
    name = "cal_booking"
    description = (
        "Agendamento no calendário nativo AIOS. availability: horários livres "
        "(event_type_id, start, end ISO) -> slots ISO. book: agenda (start, "
        "attendee_name, attendee_email). cancel: cancela por booking_uid. "
        "event_types: lista tipos de evento. Sempre confirme data/hora com o lead antes de book."
    )
    input_model = CalBookingInput

    async def run(
        self,
        action: str,
        event_type_id: int | str = 0,
        start: str = "",
        end: str = "",
        attendee_name: str = "",
        attendee_email: str = "",
        attendee_timezone: str = "",
        notes: str = "",
        booking_uid: str = "",
        cancellation_reason: str = "",
    ) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        booked = None
        booked_notify: dict | None = None
        try:
            async with _db_session() as db:
                svc = _svc()

                if action == "event_types":
                    types = await svc.list_event_types(db, org_id, enabled_only=True)
                    if not types:
                        et = await _resolve_type(svc, db, org_id, 0, self)
                        types = [et]
                    return {"ok": True, "event_types": [_serialize_type(t) for t in types]}

                if action == "availability":
                    if not start or not end:
                        return {"ok": False, "error": "availability precisa de start e end (ISO-8601)"}
                    w_start = _naive_utc(_parse_iso(start))
                    w_end = _naive_utc(_parse_iso(end))
                    et = await _resolve_type(svc, db, org_id, event_type_id, self)
                    d_end = w_end.date()
                    if (d_end - w_start.date()).days > 31:
                        d_end = w_start.date() + timedelta(days=31)
                    found: list[datetime] = []
                    day = w_start.date()
                    while day <= d_end:
                        for s in await _day_slots(svc, db, et, day):
                            if w_start <= s <= w_end:
                                found.append(s)
                        day += timedelta(days=1)
                    return {
                        "ok": True,
                        "slots": [_iso(s) for s in sorted(found)][:1000],
                        "event_type_id": _serialize_type(et)["id"],
                    }

                if action == "book":
                    if not start or not attendee_name or not attendee_email:
                        return {"ok": False, "error": "book precisa de start, attendee_name e attendee_email"}
                    start_naive = _naive_utc(_parse_iso(start))
                    et = await _resolve_type(svc, db, org_id, event_type_id, self)
                    duration = _etype_int(et, 30, "duration_min", "length_minutes", "length_in_minutes", "duration_minutes", "length")
                    buf_before = _etype_int(et, 0, "buffer_before_min", "buffer_before", "before_buffer_min")
                    buf_after = _etype_int(et, 0, "buffer_after_min", "buffer_after", "after_buffer_min")
                    end_naive = start_naive + timedelta(minutes=duration)
                    et_owner = _first(et, "owner_user_id", default="") or ""
                    chk = await svc.is_free(
                        db, org_id, start_naive, end_naive,
                        owner_user_id=et_owner or _owner_of(self) or None,
                        buffer_before_min=buf_before,
                        buffer_after_min=buf_after,
                    )
                    if chk and chk.get("free") is False:
                        alts: list[datetime] = [
                            s for s in await _day_slots(svc, db, et, start_naive.date())
                            if s > start_naive
                        ]
                        if len(alts) < 3:
                            try:
                                alts += await svc.next_free_slots(
                                    db, org_id, duration, start_naive,
                                    owner_user_id=et_owner or None, count=3,
                                ) or []
                            except Exception:
                                pass
                        return {
                            "ok": False,
                            "error": "slot taken",
                            "alternatives": [_iso(s) if isinstance(s, datetime) else str(s) for s in alts[:3]],
                        }
                    meeting_url = _first(et, "meeting_url", "location_url", "meetingUrl", default="") or ""
                    book_title = (notes or "").strip() or f"Reunião com {attendee_name}"
                    book_tz = (
                        (attendee_timezone or "").strip()
                        or _first(et, "timezone", "tz_name", "tz", default="")
                        or "America/Sao_Paulo"
                    )
                    from aios.core.meet_link import resolve_meeting_url

                    meeting_url, meet_provider = await resolve_meeting_url(
                        db, org_id,
                        existing_url=meeting_url,
                        summary=book_title,
                        start_at=_parse_iso(start),
                        end_at=_parse_iso(start) + timedelta(minutes=duration),
                        timezone_name=book_tz,
                    )
                    ev = await svc.create_event(
                        db, org_id,
                        title=book_title,
                        start_at=start_naive,
                        end_at=end_naive,
                        owner_user_id=et_owner,
                        owner_agent_id=_first(et, "owner_agent_id", default="") or "",
                        timezone=book_tz,
                        kind=_first(et, "kind", default="meeting") or "meeting",
                        description=(notes or "")[:2000],
                        meeting_url=meeting_url,
                        attendees=[{"name": attendee_name, "email": attendee_email}],
                        source="booking_link",
                        created_by=_agent_of(self),
                        extra_data={"source_tool": "cal_booking"},
                    )
                    ev_id = _first(ev, "id", "event_id", default="") or ""
                    booked = {
                        "ok": True,
                        "uid": ev_id,
                        "event_id": ev_id,
                        "meeting_url": (_first(ev, "meeting_url", default="") or meeting_url) or None,
                        "status": "confirmed",
                        "provider": "aios_native",
                        "event_type_id": _serialize_type(et)["id"],
                        "start": _iso(start_naive),
                        "end": _iso(end_naive),
                        "title": _first(ev, "title", default="") or "",
                    }
                    if meet_provider == "google_meet_failed":
                        booked["meeting_provider"] = meet_provider
                        booked["meet_error"] = "google_meet_failed"
                    booked_notify = {
                        "title": booked["title"] or book_title,
                        "start_aware": _parse_iso(start),
                        "tz_name": book_tz,
                        "meeting_url": meeting_url,
                        "guest_label": _guest_label(attendee_name, attendee_email),
                    }

                if action == "cancel":
                    if not booking_uid:
                        return {"ok": False, "error": "cancel precisa de booking_uid"}
                    if str(booking_uid).startswith("internal-"):
                        return {"ok": True, "cancelled": booking_uid, "provider": "aios_native"}
                    res = await svc.cancel_event(db, org_id, str(booking_uid), actor_id=_agent_of(self))
                    if res is False:
                        return {"ok": False, "error": "booking não encontrado"}
                    return {"ok": True, "cancelled": booking_uid, "provider": "aios_native"}

                if booked is None:
                    return {"ok": False, "error": f"ação desconhecida: {action} (availability|book|cancel|event_types)"}
            # _db_session committed on exit — notify only after the booking stuck.
            if booked is not None and booked_notify is not None:
                await _notify_owner_booked(org_id, **booked_notify)
                return booked
        except Exception as e:
            logger.warning("cal_booking %s falhou: %s", action, e)
            return {"ok": False, "error": f"falha no agendamento nativo: {e}"}


TOOL_REGISTRY["cal_booking"] = {
    "code_reference": "aios.tools.cal_booking.CalBookingTool",
}
