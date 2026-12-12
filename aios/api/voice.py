"""Voice API — TTS, chamadas outbound (SDR/support), webhook inbound."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from aios.config import settings
from aios.core.voice import place_call, synthesize, transcribe_audio
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import Agent, ChannelConnection, Conversation, Message, Team

from .deps import get_current_user, get_org_id, org_is_pixor, require_pixor_org, verify_org_access_async

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/voice", tags=["voice"])


class SayRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice: str = ""
    channel_id: str = ""


class CallRequest(BaseModel):
    to: str = Field(min_length=7, max_length=30)
    script: str = Field(min_length=1, max_length=5000)
    agent_id: str = ""
    team_id: str = ""
    channel_id: str = ""


async def _channel_config(
    db: DatabaseBackend,
    org_id: str,
    channel_id: str,
    *,
    actor_id: str | None = None,
    actor_type: str | None = "human",
    source: str = "voice.api.channel_config",
) -> dict:
    if not channel_id:
        return {}
    ch = await db.get(ChannelConnection, channel_id)
    try:
        await verify_org_access_async(
            org_id,
            ch,
            db=db,
            actor_id=actor_id,
            actor_type=actor_type,
            source=source,
            payload={"channel_id": str(channel_id), "expected_channel_type": "voice"},
        )
    except HTTPException:
        if ch is not None and str(getattr(ch, "org_id", "")) != str(org_id):
            await db.commit()
        raise
    if ch.channel_type != "voice":
        return {}
    try:
        from aios.core.secrets import decrypt_channel_config

        cfg = ch.config or {}
        if any(str(v).startswith("enc:") for v in cfg.values() if isinstance(v, str)):
            cfg = decrypt_channel_config(cfg)
        return cfg
    except Exception:
        return ch.config or {}


@router.get("/providers")
async def providers(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    await require_pixor_org(db, org_id)
    return {
        "providers": ["elevenlabs", "vapi", "retell", "selfhosted"],
        "default": settings.voice_provider,
        "selfhosted": {"tts_url": settings.voice_tts_url, "stt_url": settings.voice_stt_url},
        "bridge_configured": bool(settings.voice_bridge_url),
    }


@router.post("/say")
async def say(
    body: SayRequest,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    cfg = await _channel_config(db, org_id, body.channel_id, actor_id=user.id, source="voice.api.say")
    await require_pixor_org(db, org_id)
    res = await synthesize(body.text, cfg, body.voice)
    if not res.get("ok"):
        raise HTTPException(502, res.get("error", "tts falhou"))
    try:
        from aios.core.limits import track_usage

        await track_usage(org_id, db, messages=1, tokens=len(body.text) // 4, cost_usd=0.01)
    except Exception:
        pass
    return res


@router.post("/call")
async def call(
    body: CallRequest,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    if body.agent_id:
        ag = await db.get(Agent, body.agent_id)
        if not ag or ag.org_id != org_id or ag.agent_type not in ("sdr", "support", "closer", "manager"):
            raise HTTPException(400, "agent_id inválido (use sdr/support/closer)")
    if body.team_id:
        t = await db.get(Team, body.team_id)
        if not t or t.org_id != org_id:
            raise HTTPException(400, "team_id inválido")
    cfg = await _channel_config(db, org_id, body.channel_id, actor_id=user.id, source="voice.api.call")
    await require_pixor_org(db, org_id)
    res = await place_call(body.to, body.script, cfg, {"agent_id": body.agent_id, "team_id": body.team_id})
    from aios.core.limits import check_org_limits

    allowed, reason = await check_org_limits(org_id, db)
    if not allowed:
        logger.warning("voice call blocked: %s", reason)
        return res
    conv = Conversation(
        org_id=org_id, channel="voice", external_id=body.to,
        agent_id=body.agent_id or None, team_id=body.team_id or None,
        extra_data={"status": res.get("status"), "to": body.to},
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    db.add(Message(conversation_id=conv.id, org_id=org_id, role="assistant", content=f"[ligação {res.get('status')}] {body.script}", agent_id=body.agent_id or None))
    await db.commit()
    res["conversation_id"] = conv.id
    try:
        from aios.core.limits import track_usage

        await track_usage(org_id, db, messages=1, tokens=len(body.script) // 4, cost_usd=0.02)
    except Exception:
        pass
    return res


@router.post("/webhook")
async def webhook(request: Request, db: DatabaseBackend = Depends(get_db_backend)):
    """Inbound do bridge SIP: {from, text?, audio_base64?, agent_id?, channel_id?}."""
    secret = request.headers.get("x-voice-secret") or request.query_params.get("secret")
    if not settings.voice_webhook_secret or not secret or secret != settings.voice_webhook_secret:
        raise HTTPException(401, "secret inválido")
    if request.query_params.get("secret"):
        # The query string survives into access logs, so a shared secret sent
        # that way is written to disk on every call. Still accepted for bridge
        # compatibility; prefer the x-voice-secret header.
        logger.warning("voice bridge secret arrived in query string; use x-voice-secret header")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "json inválido")
    text = (body.get("text") or "").strip()
    if not text and body.get("audio_base64"):
        import base64

        try:
            audio = base64.b64decode(body["audio_base64"])
        except Exception:
            raise HTTPException(400, "audio_base64 inválido")
        stt = await transcribe_audio(audio, None, body.get("language", "pt"))
        text = stt.get("text", "") if stt.get("ok") else ""
    if not text:
        raise HTTPException(400, "sem texto nem áudio")
    from_number = str(body.get("from", ""))[:30]
    # When the bridge names an agent, the channel must belong to that agent's
    # org. Otherwise a caller holding only the shared bridge secret could name
    # any tenant's channel_id, or land on the global first-active fallback.
    agent_org = ""
    if body.get("agent_id"):
        from aios.db.models import Agent as _Agent
        ag = await db.get(_Agent, body["agent_id"])
        if ag:
            agent_org = ag.org_id or ""
    channel_connection_id = ""
    if body.get("channel_id"):
        ch = await db.get(ChannelConnection, body["channel_id"])
        if ch and ch.channel_type == "voice" and ch.is_active and (not agent_org or ch.org_id == agent_org):
            channel_connection_id = ch.id
    if not channel_connection_id:
        if not agent_org:
            raise HTTPException(
                400,
                "channel_id ou agent_id válido é obrigatório: sem eles não há "
                "tenant para atribuir a chamada",
            )
        q = select(ChannelConnection).where(ChannelConnection.channel_type == "voice", ChannelConnection.is_active == True, ChannelConnection.org_id == agent_org)  # noqa: E712,E501
        result = await db.execute(q.limit(1))
        first = result.scalars().first()
        if first:
            channel_connection_id = first.id
        else:
            raise HTTPException(400, "nenhum canal de voz ativo para este tenant")
    _ch = await db.get(ChannelConnection, channel_connection_id)
    if not _ch or not await org_is_pixor(db, _ch.org_id):
        raise HTTPException(403, "voice is only available for the pixor organization")
    from aios.core.dispatch import dispatch_inbound

    await dispatch_inbound(
        channel_type="voice",
        channel_connection_id=channel_connection_id,
        conversation_id="",
        text=text,
        user_id=from_number,
        extra_data={"from_number": from_number, "agent_id": body.get("agent_id", ""), "inbound_call": True},
    )
    # A hold/ack tone is fine; the CALLER'S OWN spoken text is not. This used
    # to synthesise `text` (what they just said) and return it, so a caller
    # heard themselves back. The agent's actual answer travels the normal
    # dispatch -> process_inbound -> deliver_message -> VoiceChannel.send path.
    ack = await synthesize("Olá, um instante.")
    return {
        "ok": True,
        "status": "dispatched",
        "ack_audio_base64": ack.get("audio_base64") if ack.get("ok") else None,
    }
