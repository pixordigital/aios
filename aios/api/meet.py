"""AIOS Meet API: LiveKit token mint (member + signed guest), transcript poll,
LiveKit webhooks, and the standalone /meet/{room} page (guests have no
dashboard session, same standalone-template pattern as public booking).

Org-generic: any org member can mint; guests must present the signed link
token from calendar invites. Minutes gate + one-live-room rule are enforced
here at mint time (aios/core/meet.py), never in the browser.
"""

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment as _JinjaEnv
from jinja2 import FileSystemLoader as _JinjaLoader
from pydantic import BaseModel, Field
from sqlalchemy import select

from aios.core import meet as meet_core
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import MeetingTranscriptSegment, User

from .deps import get_current_user, get_org_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/meet", tags=["meet"])
page_router = APIRouter(tags=["meet-page"])

_env = _JinjaEnv(loader=_JinjaLoader(str(Path(__file__).resolve().parent.parent / "templates")), autoescape=True)
_NO_ROBOTS = {"X-Robots-Tag": "noindex, nofollow"}


class TokenRequest(BaseModel):
    name: str = Field(default="", max_length=120)


class GuestTokenRequest(BaseModel):
    name: str = Field(default="Convidado", max_length=120)
    t: str = Field(default="", max_length=300)


def _naive_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo else dt


async def _gate_and_session(db, org_id: str, room: str):
    """Minutes + one-live-room gate, then get-or-create. HTTPException on deny."""
    if not meet_core.configured():
        raise HTTPException(503, "AIOS Meet não configurado (LiveKit indisponível)")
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


@router.post("/rooms")
async def create_room(
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Instant meeting: mint a room name + scheduled session."""
    room = meet_core.new_room_name()
    session = await _gate_and_session(db, org_id, room)
    await db.commit()
    return {"room": room, "session_id": session.id}


@router.post("/{room}/token")
async def member_token(
    room: str,
    body: TokenRequest = TokenRequest(),
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    session = await _gate_and_session(db, org_id, room)
    name = (body.name or "").strip() or (getattr(user, "name", "") or "").strip() or (user.email or "Membro").split("@")[0]
    token = meet_core.mint_token(room, f"u:{user.id}", name[:120], "member", org_id)
    await db.commit()
    _start_bot(room, org_id)
    ws_url, _, _ = meet_core._lk_cfg()
    return {"token": token, "ws_url": ws_url, "room": room, "session_id": session.id, "name": name}


@router.post("/{room}/guest-token")
async def guest_token(
    room: str,
    body: GuestTokenRequest,
    db: DatabaseBackend = Depends(get_db_backend),
):
    verified = meet_core.verify_guest_token(body.t, room)
    if not verified:
        raise HTTPException(401, "Link inválido ou expirado")
    org_id, _exp = verified
    session = await _gate_and_session(db, org_id, room)
    name = (body.name or "").strip()[:120] or "Convidado"
    token = meet_core.mint_token(room, f"g:{uuid4().hex[:8]}", name, "guest", org_id)
    await db.commit()
    _start_bot(room, org_id)
    ws_url, _, _ = meet_core._lk_cfg()
    return {"token": token, "ws_url": ws_url, "room": room, "session_id": session.id, "name": name}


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


@page_router.get("/meet", response_class=HTMLResponse)
async def meet_landing_page(request: Request):
    tpl = _env.get_template("meet_page.html")
    html = tpl.render(room="", guest_t="", event_id="")
    return HTMLResponse(html, headers=_NO_ROBOTS)


@page_router.get("/meet/{room}", response_class=HTMLResponse)
async def meet_page(room: str, request: Request):
    tpl = _env.get_template("meet_page.html")
    html = tpl.render(room=room, guest_t=request.query_params.get("t", ""), event_id=request.query_params.get("event", ""))
    return HTMLResponse(html, headers=_NO_ROBOTS)
