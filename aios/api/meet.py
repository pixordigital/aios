"""AIOS Meet API: LiveKit token mint (member + signed guest), transcript poll,
LiveKit webhooks, and the standalone /meet/{room} page (guests have no
dashboard session, same standalone-template pattern as public booking).

Org-generic: any org member can mint; guests must present the signed link
token from calendar invites. Minutes gate + one-live-room rule are enforced
here at mint time (aios/core/meet.py), never in the browser.
"""

import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlencode
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import ChoiceLoader as _ChoiceLoader
from jinja2 import Environment as _JinjaEnv
from jinja2 import FileSystemLoader as _JinjaLoader
from pydantic import BaseModel, Field
from sqlalchemy import select

from aios.core import meet as meet_core
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import (
    Agent,
    Conversation,
    MeetingSession,
    MeetingTranscriptSegment,
    Message,
    Organization,
    User,
    is_pixor_slug,
)

from .deps import get_current_user, get_org_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/meet", tags=["meet"])
page_router = APIRouter(tags=["meet-page"])

_env = _JinjaEnv(
    loader=_ChoiceLoader([
        _JinjaLoader(str(Path(__file__).resolve().parent.parent / "templates")),
        _JinjaLoader(str(Path(__file__).resolve().parent.parent / "dashboard" / "templates")),
    ]),
    autoescape=True,
)
_NO_ROBOTS = {"X-Robots-Tag": "noindex, nofollow"}


class TokenRequest(BaseModel):
    name: str = Field(default="", max_length=120)


class GuestTokenRequest(BaseModel):
    name: str = Field(default="Convidado", max_length=120)
    t: str = Field(default="", max_length=300)


class LinkRequest(BaseModel):
    title: str = Field(default="", max_length=255)
    event_id: str = Field(default="", max_length=80)
    provider: str = Field(default="", max_length=30)
    visibility: Literal["public", "dashboard"] = "public"


class ChatAgentRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


def _naive_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo else dt


async def _gate_and_session(db, org_id: str, room: str):
    """Minutes + one-live-room gate, then get-or-create. HTTPException on deny."""
    if not meet_core.configured():
        raise HTTPException(503, "AIOS Meet não configurado (LiveKit indisponível)")
    if not await meet_core.org_can_create_meet_links(db, org_id):
        raise HTTPException(403, "Apenas a organização Pixor cria links de reunião. Outras organizações pedem a videochamada ao assistente da Pixor e entram pelo link AIOS Meet enviado na confirmação.")
    await meet_core.expire_stale_live(db, org_id)
    allowed, reason = await meet_core.check_meeting_allowed(db, org_id)
    if not allowed:
        raise HTTPException(403, reason)
    session = await meet_core.get_or_create_session(db, org_id, room)
    if session.status == "scheduled" and await meet_core.org_has_live_session(db, org_id, exclude_room=room):
        raise HTTPException(409, "Já há uma reunião ativa nesta organização")
    return session


def _start_bot(room: str, org_id: str) -> None:
    try:
        from aios.core.meet_agent import ensure_bot

        asyncio.create_task(ensure_bot(room, org_id))
    except Exception:
        logger.warning("meet: bot start falhou para sala %s", room, exc_info=True)


def _ws_url(request: Request) -> str:
    """Same-origin signaling URL for the page's public host (Pages proxy sets
    x-public-host; direct sslip/IP requests fall back to settings)."""
    public_host = (request.headers.get("x-public-host") or "").strip()
    if public_host:
        return f"wss://{public_host}/livekit"
    ws_url, _, _ = meet_core._lk_cfg()
    return ws_url


@router.post("/rooms")
async def create_room(
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Instant meeting: mint a room name + scheduled session."""
    if not await meet_core.org_can_create_meet_links(db, org_id):
        raise HTTPException(403, "Apenas a organização Pixor cria links de reunião. Outras organizações pedem a videochamada ao assistente da Pixor e entram pelo link AIOS Meet enviado na confirmação.")
    room = meet_core.new_room_name()
    session = await _gate_and_session(db, org_id, room)
    await db.commit()
    return {"room": room, "session_id": session.id}


@router.get("/{room}/me-name")
async def me_name(
    room: str,
    user: User = Depends(get_current_user),
):
    name = (getattr(user, "name", "") or "").strip() or (user.email or "Membro").split("@")[0]
    return {"name": name[:120]}


@router.post("/{room}/token")
async def member_token(
    room: str,
    request: Request,
    body: TokenRequest = TokenRequest(),
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    session = await _gate_and_session(db, org_id, room)
    name = (body.name or "").strip() or (getattr(user, "name", "") or "").strip() or (user.email or "Membro").split("@")[0]
    _role = "member"
    token = meet_core.mint_token(room, f"u:{user.id}", name[:120], "member", org_id)
    await db.commit()
    _start_bot(room, org_id)
    return {"token": token, "ws_url": _ws_url(request), "room": room, "session_id": session.id, "name": name, "role": _role}


@router.post("/{room}/guest-token")
async def guest_token(
    room: str,
    request: Request,
    body: GuestTokenRequest,
    db: DatabaseBackend = Depends(get_db_backend),
):
    verified = meet_core.verify_guest_token(body.t, room)
    if not verified:
        raise HTTPException(401, "Link inválido ou expirado")
    org_id, _exp = verified
    session = await _gate_and_session(db, org_id, room)
    name = (body.name or "").strip()[:120] or "Convidado"
    _role = "guest"
    token = meet_core.mint_token(room, f"g:{uuid4().hex[:8]}", name, "guest", org_id)
    await db.commit()
    _start_bot(room, org_id)
    return {"token": token, "ws_url": _ws_url(request), "room": room, "session_id": session.id, "name": name, "role": _role}


def _lk_auth(request: Request) -> dict:
    payload = meet_core.decode_token(request.headers.get("x-meet-token", ""))
    if not payload:
        raise HTTPException(401, "Token de reunião inválido")
    return meet_core.metadata_of(payload)


@router.get("/{room}/transcript")
async def transcript(
    room: str,
    request: Request,
    after: str = "",
    db: DatabaseBackend = Depends(get_db_backend),
):
    meta = _lk_auth(request)
    session = await meet_core.get_session(db, room)
    if session is None or str(session.org_id) != str(meta.get("org_id", "")):
        raise HTTPException(404, "Reunião não encontrada")
    stmt = (
        select(MeetingTranscriptSegment)
        .where(MeetingTranscriptSegment.session_id == session.id)
        .order_by(MeetingTranscriptSegment.seg_at.asc(), MeetingTranscriptSegment.id.asc())
    )
    if after:
        try:
            after_dt = _naive_utc(datetime.fromisoformat(after))
            stmt = stmt.where(MeetingTranscriptSegment.seg_at > after_dt)
        except ValueError:
            pass
    segs = (await db.execute(stmt)).scalars().all()
    return {
        "status": session.status,
        "summary": session.summary or "",
        "coach_tips": (session.extra_data or {}).get("coach_tips") or [],
        "segments": [
            {
                "id": s.id,
                "speaker": s.speaker_name,
                "text": s.text,
                "seg_at": s.seg_at.isoformat() if s.seg_at else "",
            }
            for s in segs
        ],
    }


# --- instant / scheduled links (owner + agent paths) --------------------------

class BookPixorRequest(BaseModel):
    start_iso: str = Field(min_length=10, max_length=40)
    duration_min: int = Field(default=30, ge=15, le=120)
    client_name: str = Field(default="", max_length=120)
    client_email: str = Field(default="", max_length=254)
    notes: str = Field(default="", max_length=2000)


@router.post("/book-pixor")
async def book_pixor_meeting(
    body: BookPixorRequest,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Non-pixor orgs book a video call WITH the pixor owner via his PA.

    Availability is checked against the owner's calendar first: busy
    returns alternatives without creating anything; free creates a pending
    request the owner accepts (event + AIOS Meet link minted in pixor org,
    confirmation delivered to the requester's dashboard assistant thread).
    """
    if await meet_core.org_can_create_meet_links(db, org_id):
        raise HTTPException(403, "Sua organização já cria links diretamente em Nova reunião.")
    from sqlalchemy import select as _sel

    from aios.db.models import Organization as _Org

    pixor = (await db.execute(_sel(_Org).where(_Org.slug == "pixor"))).scalars().first()
    if pixor is None:
        raise HTTPException(503, "Agenda da Pixor indisponível no momento")
    raw = (body.start_iso or "").strip()
    try:
        start = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, "Data/hora inválida")
    if start.tzinfo is None:
        from zoneinfo import ZoneInfo

        start = start.replace(tzinfo=ZoneInfo("America/Sao_Paulo"))
    client_email = (body.client_email or "").strip()
    if client_email and "@" not in client_email:
        raise HTTPException(422, "E-mail inválido")
    req_org = await db.get(_Org, str(org_id))
    org_label = (req_org.name if req_org else "") or str(org_id)
    from aios.tools.schedule_requests import RequestOwnerTimeTool

    tool = RequestOwnerTimeTool()
    tool._org_id = str(pixor.id)
    tool._actor_user_id = str(user.id)
    tool._agent_id = "meet-book-pixor"
    res = await tool.run(
        reason=f"Videochamada pedida pela organização {org_label} via AIOS Meet",
        decision_needed="Confirmar videochamada com o cliente da organização parceira",
        duration_min=body.duration_min,
        proposed_start_iso=start.isoformat(),
        meeting=True,
        client_name=(body.client_name or "").strip() or (user.email or ""),
        materials=(body.notes or "").strip(),
    )
    if not res.get("ok"):
        return {"ok": False, "free": res.get("free"), "alternatives": res.get("alternatives") or [], "error": res.get("error") or "não foi possível registrar o pedido"}
    try:
        from aios.db.models import ScheduleRequest

        rq = await db.get(ScheduleRequest, res["request_id"])
        if rq:
            extra = dict(rq.extra_data or {})
            extra["client_org_id"] = str(org_id)
            extra["client_user_id"] = str(user.id)
            if client_email:
                extra["client_email"] = client_email
            rq.extra_data = extra
            await db.commit()
    except Exception:
        logger.debug("book-pixor stamp failed", exc_info=True)
    return {"ok": True, "request_id": res["request_id"], "proposed_start": res.get("proposed_start"), "duplicate": bool(res.get("duplicate"))}


@router.get("/book-pixor/slots")
async def book_pixor_slots(
    date_q: str = Query(..., alias="date"),
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Free pixor-owner slots for one day (Cal-style picker data)."""
    from datetime import date as _date

    try:
        day = _date.fromisoformat(date_q[:10])
    except Exception:
        raise HTTPException(422, "Data inválida")
    from aios.api.schedule import _ensure_pixor_booking_type, _slots_payload

    et = await _ensure_pixor_booking_type(db)
    if et is None:
        raise HTTPException(503, "Agenda da Pixor indisponível no momento")
    slots = await _slots_payload(db, et, day, "America/Sao_Paulo")
    return {"slots": [s["start_iso_utc"] for s in slots], "date": day.isoformat()}


@router.get("/book-pixor/{request_id}/status")
async def book_pixor_status(
    request_id: str,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Requester polls their pixor booking: pending -> accepted (+link)."""
    from aios.db.models import ScheduleRequest

    req = await db.get(ScheduleRequest, request_id)
    if req is None:
        raise HTTPException(404, "Pedido não encontrado")
    extra = req.extra_data or {}
    is_owner_side = await meet_core.org_can_create_meet_links(db, org_id)
    if not is_owner_side and str(extra.get("client_user_id") or "") != str(user.id):
        raise HTTPException(404, "Pedido não encontrado")
    return {
        "status": req.status,
        "proposed_start": req.proposed_start.isoformat() if req.proposed_start else None,
        "meeting_url": extra.get("meeting_url") or "",
    }


@router.post("/links")
async def create_link(
    body: LinkRequest,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    if not await meet_core.org_can_create_meet_links(db, org_id):
        raise HTTPException(403, "Apenas a organização Pixor cria links de reunião. Outras organizações pedem a videochamada ao assistente da Pixor e entram pelo link AIOS Meet enviado na confirmação.")
    await meet_core.expire_stale_live(db, org_id)
    allowed, reason = await meet_core.check_meeting_allowed(db, org_id)
    if not allowed:
        raise HTTPException(403, reason)
    # Dashboard links are pixor-org only; every other org silently stays public.
    org = await db.get(Organization, org_id)
    is_pixor = bool(org and is_pixor_slug(org.slug))
    visibility = body.visibility
    if "visibility" not in body.model_fields_set and org is not None:
        from aios.core.org_settings import get_org_secret

        extra = org.extra_data if isinstance(org.extra_data, dict) else {}
        org_default = (
            get_org_secret(extra, "meet_default_link_visibility")
            or str(extra.get("meet_default_link_visibility") or "")
        ).strip().lower()
        if org_default in ("public", "dashboard"):
            visibility = org_default
    if not is_pixor:
        visibility = "public"
    title = body.title
    end_at = None
    if body.event_id:
        from aios.core.schedule_service import get_event

        ev = await get_event(db, org_id, body.event_id)
        if ev is None:
            raise HTTPException(404, "Evento não encontrado")
        title = title or (ev.title or "")
        end_at = ev.end_at
    url, room, provider = await meet_core.create_link_for_event(
        db, org_id, title=title, event_id=body.event_id or None, end_at=end_at,
        provider=body.provider,
    )
    if not url:
        raise HTTPException(503, "AIOS Meet não configurado (LiveKit indisponível)")
    effective_visibility = "public"
    if visibility == "dashboard" and is_pixor and provider == "aios_meet" and room:
        url = meet_core.dashboard_meeting_url(room)
        effective_visibility = "dashboard"
        if body.event_id:
            from aios.core.schedule_service import update_event

            await update_event(db, org_id, body.event_id, meeting_url=url)
    await db.commit()
    return {"ok": True, "link": url, "room": room, "event_id": body.event_id, "provider": provider, "visibility": effective_visibility}


# --- active meeting (landing card + manual close) ------------------------------

@router.get("/active")
async def active_meeting(
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await meet_core.expire_stale_live(db, org_id)
    await db.commit()
    session = (await db.execute(
        select(MeetingSession).where(
            MeetingSession.org_id == org_id, MeetingSession.status == "live",
        ).order_by(MeetingSession.started_at.desc()).limit(1)
    )).scalars().first()
    if session is None:
        return {"room": None}
    return {
        "room": session.room_name,
        "title": session.title or "",
        "started_at": session.started_at.isoformat() if session.started_at else "",
    }


@router.post("/{room}/close")
async def close_meeting(
    room: str,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    session = await meet_core.get_session(db, room)
    if session is None or str(session.org_id) != str(org_id):
        raise HTTPException(404, "Reunião não encontrada")
    await meet_core.delete_room(room)
    if session.status != "ended":
        now = meet_core._utcnow_naive()
        start = session.started_at or now
        session.status = "ended"
        session.ended_at = now
        session.duration_seconds = max(0, int((now - start).total_seconds()))
    await db.commit()
    return {"ok": True, "room": room}


# --- Google identity for guests (display name/email only; no org access) ------

@router.get("/{room}/google/login")
async def google_login(room: str, t: str = "", db: DatabaseBackend = Depends(get_db_backend)):
    from aios.config import settings

    if not meet_core.google_configured():
        raise HTTPException(503, "Entrar com Google não configurado")
    org_id = None
    if t:
        verified = meet_core.verify_guest_token(t, room)
        org_id = verified[0] if verified else None
    if not org_id:
        session = await meet_core.get_session(db, room)
        org_id = str(session.org_id) if session else None
    if not org_id:
        raise HTTPException(404, "Reunião não encontrada")
    state = meet_core.make_google_state(room, org_id, int(time.time()) + 600)
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": f"{meet_core.public_base()}/api/meet/auth/google/callback",
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "access_type": "online",
        "prompt": "select_account",
    }
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))


@router.get("/auth/google/callback")
async def google_callback(code: str = "", state: str = "", error: str = ""):
    from aios.config import settings

    base = meet_core.public_base()
    room = ""
    try:
        import base64 as _b64

        payload_b64 = str(state).split(".", 1)[0]
        raw = _b64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)).decode()
        room = raw.split("|")[1]
    except Exception:
        room = ""
    target = f"{base}/meet/{room}" if room else f"{base}/meet"
    org_id = meet_core.verify_google_state(state, room) if room else None
    if error or not code or not org_id:
        return RedirectResponse(target + "?error=google")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            tok_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": f"{base}/api/meet/auth/google/callback",
                    "grant_type": "authorization_code",
                },
            )
            tok_data = tok_resp.json() if tok_resp.status_code < 400 else {}
            access = tok_data.get("access_token") or ""
            if not access:
                return RedirectResponse(target + "?error=google")
            info_resp = await client.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {access}"},
            )
            info = info_resp.json() if info_resp.status_code < 400 else {}
    except Exception:
        logger.warning("meet: google callback falhou", exc_info=True)
        return RedirectResponse(target + "?error=google")
    name = (info.get("name") or (info.get("email") or "Convidado").split("@")[0] or "Convidado")[:120]
    token = meet_core.make_guest_token(org_id, room, int(time.time()) + 2 * 3600)
    return RedirectResponse(f"{target}?t={token}&name={quote(name)}")


# --- @assistant in-meeting chat (personal secretary agent) ---------------------

async def _meet_conversation(db, org_id: str, session_id: str, *, create: bool = False):
    agent = (await db.execute(
        select(Agent).where(
            Agent.org_id == org_id, Agent.agent_type == "personal_assistant", Agent.status == "active",
        ).order_by(Agent.created_at.asc())
    )).scalars().first()
    if agent is None:
        return None, None
    conv = (await db.execute(
        select(Conversation).where(
            Conversation.org_id == org_id, Conversation.agent_id == agent.id,
            Conversation.external_id == f"meet:{session_id}",
        )
    )).scalars().first()
    if conv is None and create:
        conv = Conversation(
            org_id=org_id, agent_id=agent.id, channel="meet",
            external_id=f"meet:{session_id}",
            extra_data={"source": "meet_agent_chat", "session_id": session_id},
        )
        db.add(conv)
        await db.flush()
    return agent, conv


def _session_for_room_or_404(session, meta) -> None:
    if session is None or str(session.org_id) != str(meta.get("org_id", "")):
        raise HTTPException(404, "Reunião não encontrada")


@router.post("/{room}/chat-agent")
async def chat_agent(
    room: str,
    body: ChatAgentRequest,
    request: Request,
    db: DatabaseBackend = Depends(get_db_backend),
):
    meta = _lk_auth(request)
    session = await meet_core.get_session(db, room)
    _session_for_room_or_404(session, meta)
    org_id = str(session.org_id)
    agent, conv = await _meet_conversation(db, org_id, session.id, create=True)
    if agent is None:
        raise HTTPException(404, "Nenhum agente pessoal ativo nesta organização")
    content = body.message.strip()
    if not content:
        raise HTTPException(400, "message required")
    msg = Message(conversation_id=conv.id, role="user", content=content[:2000], org_id=org_id)
    db.add(msg)
    await db.commit()
    await db.refresh(msg)

    from aios.core.limits import check_org_limits

    allowed, reason = await check_org_limits(org_id, db)
    if not allowed:
        reply = Message(conversation_id=conv.id, role="assistant", content=f"⚠️ {reason}", org_id=org_id)
        db.add(reply)
        await db.commit()
        return {"ok": True, "user_message_id": msg.id, "limited": True}

    owner_user_id = ""
    try:
        from aios.core.personal_briefing import owner_user_ids

        owners = await owner_user_ids(db, org_id)
        owner_user_id = str(owners[0]) if owners else ""
    except Exception:
        logger.warning("meet: owner lookup falhou org=%s", org_id, exc_info=True)

    from aios.core.dead_letter import write_dlq
    from aios.tasks.queue import enqueue_task

    turn = {
        "message_id": msg.id,
        "conversation_id": conv.id,
        "text": content,
        "org_id": org_id,
        "user_id": owner_user_id,
    }
    job = await enqueue_task(
        "aios.tasks.jobs.conversation_turn_job", turn, _job_id=f"conv-turn:{msg.id}",
    )
    if job is None:
        await write_dlq(
            direction="outbound", channel_type="meet",
            job_name="aios.tasks.jobs.conversation_turn_job",
            payload={"args": [turn], "kwargs": {}},
            error="enqueue failed: redis unavailable",
            org_id=org_id, conversation_id=conv.id,
        )
    try:
        from aios.core.meet_agent import speak_when_ready

        asyncio.create_task(speak_when_ready(room, conv.id, msg.id))
    except Exception:
        logger.warning("meet: speak_when_ready falhou sala=%s", room, exc_info=True)
    return {"ok": True, "user_message_id": msg.id}


@router.get("/{room}/agent-chat")
async def agent_chat(
    room: str,
    request: Request,
    after_ts: str = "",
    db: DatabaseBackend = Depends(get_db_backend),
):
    meta = _lk_auth(request)
    session = await meet_core.get_session(db, room)
    _session_for_room_or_404(session, meta)
    _agent, conv = await _meet_conversation(db, str(session.org_id), session.id, create=False)
    if conv is None:
        return {"messages": []}
    stmt = (
        select(Message)
        .where(Message.conversation_id == conv.id, Message.role != "system")
        .order_by(Message.created_at.asc(), Message.id.asc())
        .limit(100)
    )
    if after_ts:
        try:
            after_dt = _naive_utc(datetime.fromisoformat(after_ts))
            stmt = stmt.where(Message.created_at > after_dt)
        except ValueError:
            pass
    msgs = (await db.execute(stmt)).scalars().all()
    return {
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content or "",
                "ts": m.created_at.isoformat() if m.created_at else "",
            }
            for m in msgs
        ]
    }


@router.post("/{room}/share-link")
async def share_link(room: str, request: Request, db: DatabaseBackend = Depends(get_db_backend)):
    """Fresh signed guest link for an existing room (copy-to-share buttons)."""
    org_id = None
    payload = meet_core.decode_token(request.headers.get("x-meet-token", ""))
    if payload:
        org_id = str(meet_core.metadata_of(payload).get("org_id") or "") or None
    if not org_id:
        from aios.api.auth import _verify_jwt_token

        cookie_tok = request.cookies.get("aios_token") or ""
        cpayload = _verify_jwt_token(cookie_tok) if cookie_tok else None
        if cpayload and cpayload.get("type") == "access":
            user = await db.get(User, cpayload.get("sub") or "")
            org_id = str(user.org_id) if user else None
    if not org_id:
        raise HTTPException(401, "Token de reunião inválido")
    if not await meet_core.org_can_create_meet_links(db, org_id):
        raise HTTPException(403, "Apenas a organização Pixor cria links de reunião. Outras organizações pedem a videochamada ao assistente da Pixor e entram pelo link AIOS Meet enviado na confirmação.")
    session = await meet_core.get_session(db, room)
    if session is None or str(session.org_id) != str(org_id):
        raise HTTPException(404, "Reunião não encontrada")
    link = meet_core.mint_room_guest_link(org_id, room)
    if not link:
        raise HTTPException(503, "Link público não configurado")
    return {"link": link, "room": room}


@router.post("/webhooks")
async def webhooks(request: Request):
    body = await request.body()
    payload = meet_core.verify_webhook(body, request.headers.get("authorization", ""))
    if not payload:
        raise HTTPException(401, "Webhook inválido")
    event = payload.get("event", "")
    room_name = ((payload.get("room") or {}).get("name") or "")
    if room_name and event in ("room_started", "room_finished", "participant_joined"):
        from aios.db.engine import async_session

        finished_session_id = None
        async with async_session() as sess:
            session = await meet_core.get_session(sess, room_name)
            if session is not None:
                now = meet_core._utcnow_naive()
                if event in ("room_started", "participant_joined") and session.status == "scheduled":
                    session.status = "live"
                    session.started_at = session.started_at or now
                elif event == "room_finished" and session.status != "ended":
                    session.status = "ended"
                    session.ended_at = now
                    start = session.started_at or now
                    session.duration_seconds = max(0, int((now - start).total_seconds()))
                    finished_session_id = session.id
                await sess.commit()
        if finished_session_id:
            try:
                from aios.core.meet_agent import post_meeting

                asyncio.create_task(post_meeting(finished_session_id))
            except Exception:
                logger.warning("meet: post_meeting agendamento falhou", exc_info=True)
    return {"ok": True}


async def _org_pixor_status(request: Request) -> bool | None:
    """True=cookie user org is pixor, False=other org member, None=guest."""
    try:
        from aios.api.auth import _verify_jwt_token
        from aios.db.engine import async_session
        from aios.db.models import Organization, User, is_pixor_slug

        tok = request.cookies.get("aios_token") or ""
        payload = _verify_jwt_token(tok) if tok else None
        if not payload or payload.get("type") != "access":
            return None
        async with async_session() as db:
            user = await db.get(User, payload.get("sub") or "")
            if not user:
                return None
            org = await db.get(Organization, str(user.org_id))
            return bool(org and is_pixor_slug(org.slug)) if org else None
    except Exception:
        return None


@page_router.get("/meet", response_class=HTMLResponse)
async def meet_landing_page(request: Request):
    tpl = _env.get_template("meet_page.html")
    html = tpl.render(room="", guest_t="", event_id="", google_enabled=meet_core.google_configured(), link_choice=(await _org_pixor_status(request)) is True, book_pixor=(await _org_pixor_status(request)) is False)
    return HTMLResponse(html, headers=_NO_ROBOTS)


@page_router.get("/meet/{room}", response_class=HTMLResponse)
async def meet_page(room: str, request: Request):
    tpl = _env.get_template("meet_page.html")
    html = tpl.render(room=room, guest_t=request.query_params.get("t", ""), event_id=request.query_params.get("event", ""), google_enabled=meet_core.google_configured(), link_choice=(await _org_pixor_status(request)) is True, book_pixor=(await _org_pixor_status(request)) is False)
    return HTMLResponse(html, headers=_NO_ROBOTS)


class MeetBgRequest(BaseModel):
    bg_type: str = Field(default="none", pattern="^(none|blur|color|stock|custom)$")
    blur: int = Field(default=12, ge=0, le=30)
    color: str = Field(default="#08090b", pattern="#[0-9a-fA-F]{6}")
    stock: str = Field(default="", max_length=32)
    touchup: int = Field(default=0, ge=0, le=10)
    light: int = Field(default=0, ge=-50, le=50)
    fx_preset: str = Field(default="none", pattern="^(none|warm|cool|mono)$")


@router.get("/{room}/background")
async def get_meet_background(room: str, request: Request, db: DatabaseBackend = Depends(get_db_backend)):
    """Get background settings for a meeting room (org defaults + session override)."""
    meta = _lk_auth(request)
    session = await meet_core.get_session(db, room)
    _session_for_room_or_404(session, meta)
    org_id = str(session.org_id)
    from aios.db.models import Organization
    org = await db.get(Organization, org_id)
    extra = org.extra_data if org else {}
    return {
        "bg_type": extra.get("meet_bg_type", "none"),
        "blur": int(extra.get("meet_bg_blur", "12") or "12"),
        "color": extra.get("meet_bg_color", "#08090b") or "#08090b",
        "stock": extra.get("meet_bg_stock", "") or "",
        "touchup": int(extra.get("meet_fx_touchup", "0") or "0"),
        "light": int(extra.get("meet_fx_light", "0") or "0"),
        "fx_preset": extra.get("meet_fx_preset", "none") or "none",
    }


@router.post("/{room}/background")
async def set_meet_background(room: str, body: MeetBgRequest, request: Request, db: DatabaseBackend = Depends(get_db_backend)):
    """Save background settings for a meeting room (persists to org)."""
    meta = _lk_auth(request)
    session = await meet_core.get_session(db, room)
    _session_for_room_or_404(session, meta)
    if str(meta.get("role") or "") != "member":
        # Guests may preview effects locally this session, but only members
        # persist org defaults (a guest must not repaint everyone's camera).
        return {"ok": True}
    org_id = str(session.org_id)
    from aios.db.models import Organization
    org = await db.get(Organization, org_id)
    if not org:
        raise HTTPException(404, "Organização não encontrada")
    extra = dict(org.extra_data or {})
    extra["meet_bg_type"] = body.bg_type
    extra["meet_bg_blur"] = str(body.blur)
    extra["meet_bg_color"] = body.color
    extra["meet_bg_stock"] = body.stock
    extra["meet_fx_touchup"] = str(body.touchup)
    extra["meet_fx_light"] = str(body.light)
    extra["meet_fx_preset"] = body.fx_preset
    org.extra_data = extra
    await db.commit()
    return {"ok": True}
