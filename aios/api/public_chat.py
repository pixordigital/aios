"""Public (unauthenticated) web chat for the pixor org.

Homepage widget talks here: POST /session mints a guest identity cookie,
POST /messages dispatches into the normal inbound pipeline as channel
"web", GET /messages polls the persisted thread for that guest only.

The guest id IS the conversation identity: _process_inbound_once keys the
thread by (org, channel, connection, external_id=user_id), so a guest can
only ever read messages whose conversation external_id matches their own
cookie. There is no way to name another guest's thread from here.
"""

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from aios.api.ratelimit import limiter
from aios.core.dispatch import dispatch_inbound
from aios.db.engine import get_db
from aios.db.models import ChannelConnection, Conversation, Message, Organization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/public/chat", tags=["public-chat"])

PUBLIC_CHAT_DAILY_CAP = 500
_GUEST_COOKIE = "aios_guest"
_GUEST_COOKIE_MAX_AGE = 180 * 24 * 3600
_SUPPORTED = {"pt", "en", "es"}
SECTION_ALLOWLIST = {
    "hero", "agentes", "customizacao", "suite-arvo", "knowledge", "features",
    "channels", "governanca", "calculadora", "planos", "final",
}
_WELCOME_BY_LANG = {
    "pt": "Oi! Que bom ter você aqui. Sou o assistente virtual da Pixor. Me conta um pouco sobre o seu negócio — o que você procura ou onde sua empresa mais precisa de ajuda hoje?",
    "en": "Hey! Good to have you here. I'm Pixor's virtual assistant. Tell me a little about your business — what are you looking for, or where does your company need the most help today?",
    "es": "¡Hola! Qué bueno tenerte por aquí. Soy el asistente virtual de Pixor. Cuéntame un poco sobre tu negocio — ¿qué buscas o en qué necesita más ayuda tu empresa hoy?",
}
_DEFAULT_WELCOME = _WELCOME_BY_LANG["pt"]
_DAILY_TTL_SEC = 36 * 3600


def _normalize_locale(value) -> str | None:
    lang = str(value or "").strip().lower().split("-")[0].strip()
    return lang if lang in _SUPPORTED else None


def _pick_welcome(config, locale) -> str:
    config = config or {}
    lang = _normalize_locale(locale) or "pt"
    return (
        config.get(f"welcome_text_{lang}")
        or config.get("welcome_text")
        or _WELCOME_BY_LANG[lang]
    )


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _guest_id(request: Request) -> str | None:
    for candidate in (request.cookies.get(_GUEST_COOKIE), request.headers.get("x-guest-id")):
        if candidate and _is_uuid(candidate):
            return str(uuid.UUID(candidate))
    return None


def _cf_ip_key(request: Request) -> str:
    cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
    if cf_ip:
        return cf_ip
    forwarded = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client is not None and request.client.host:
        return request.client.host
    return "127.0.0.1"


async def _resolve_connection(db: AsyncSession) -> ChannelConnection | None:
    org = (await db.execute(
        select(Organization).where(Organization.slug == "pixor")
    )).scalars().first()
    if org is None:
        return None
    rows = (await db.execute(
        select(ChannelConnection)
        .where(
            ChannelConnection.org_id == org.id,
            ChannelConnection.channel_type == "web",
            ChannelConnection.is_active == True,  # noqa: E712
        )
        .order_by(ChannelConnection.created_at)
    )).scalars().all()
    for conn in rows:
        if (conn.config or {}).get("public_enabled"):
            return conn
    return None


async def _daily_count(conn_id: str) -> int | None:
    """INCR today's counter for this connection; None on any Redis failure."""
    try:
        from aios.tasks.queue import get_redis_pool

        redis = await get_redis_pool()
        day = datetime.now(timezone.utc).date().isoformat()
        key = f"public_chat:{conn_id}:{day}"
        count = int(await redis.incr(key))
        if count == 1:
            await redis.expire(key, _DAILY_TTL_SEC)
        return count
    except Exception:
        logger.warning("public_chat daily counter unavailable", exc_info=True)
        return None


@router.post("/session")
@limiter.limit("60/minute", key_func=_cf_ip_key)
async def create_session(request: Request, db: AsyncSession = Depends(get_db)):
    conn = await _resolve_connection(db)
    if conn is None:
        raise HTTPException(404, "chat indisponível")
    gid = _guest_id(request) or str(uuid.uuid4())
    config = conn.config or {}
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        body = {}
    locale = _normalize_locale(body.get("locale")) or _normalize_locale(
        (request.headers.get("accept-language") or "").split(",")[0]
    )
    secure = (
        request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
    )
    response = JSONResponse({
        "ok": True,
        "guest_id": gid,
        "welcome": _pick_welcome(config, locale),
        "name": conn.label or "AIOS",
    })
    response.set_cookie(
        _GUEST_COOKIE, gid,
        httponly=True, samesite="lax", path="/",
        max_age=_GUEST_COOKIE_MAX_AGE, secure=secure,
    )
    return response


@router.post("/messages")
@limiter.limit("30/hour", key_func=_cf_ip_key)
async def post_message(request: Request, db: AsyncSession = Depends(get_db)):
    conn = await _resolve_connection(db)
    if conn is None:
        raise HTTPException(404, "chat indisponível")
    gid = _guest_id(request)
    if gid is None:
        raise HTTPException(401, "sessão necessária")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(422, "corpo inválido") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "corpo inválido")
    text = str(body.get("text") or "").strip()
    if not text or len(text) > 2000:
        raise HTTPException(422, "texto deve ter entre 1 e 2000 caracteres")
    client_msg_id = str(body.get("client_msg_id") or "").strip()
    if not _is_uuid(client_msg_id):
        raise HTTPException(422, "client_msg_id inválido")
    src = str(body.get("src") or "")[:64]
    locale = _normalize_locale(str(body.get("locale") or "")[:16])
    _raw_section = body.get("section")
    section = (
        _raw_section.strip().lower()[:32]
        if isinstance(_raw_section, str) else ""
    )
    if section not in SECTION_ALLOWLIST:
        section = ""

    count = await _daily_count(conn.id)
    if count is not None and count > PUBLIC_CHAT_DAILY_CAP:
        raise HTTPException(
            429,
            "No momento não consigo receber novas mensagens. "
            "Tente mais tarde ou fale direto pelo WhatsApp.",
        )
    extra_data = {
        "source": "public_web",
        "guest_id": gid,
        "msg_id": f"public:{client_msg_id}",
        "src": src,
    }
    if locale:
        extra_data["locale"] = locale
    if section:
        extra_data["section"] = section
    await dispatch_inbound(
        channel_type="web",
        channel_connection_id=conn.id,
        conversation_id="",
        text=text,
        user_id=gid,
        extra_data=extra_data,
    )
    return JSONResponse({"ok": True}, status_code=202)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@router.get("/messages")
@limiter.limit("120/minute", key_func=_cf_ip_key)
async def get_messages(
    request: Request,
    after_ts: str | None = None,
    after_id: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    conn = await _resolve_connection(db)
    if conn is None:
        raise HTTPException(404, "chat indisponível")
    gid = _guest_id(request)
    if gid is None:
        raise HTTPException(401, "sessão necessária")
    conv = (await db.execute(
        select(Conversation)
        .where(
            Conversation.org_id == conn.org_id,
            Conversation.channel == "web",
            Conversation.channel_connection_id == conn.id,
            Conversation.external_id == gid,
        )
        .order_by(Conversation.created_at.desc())
    )).scalars().first()
    if conv is None:
        return []
    query = select(Message).where(Message.conversation_id == conv.id)
    ts = _parse_ts(after_ts)
    if ts is not None:
        if after_id:
            query = query.where(or_(
                Message.created_at > ts,
                and_(Message.created_at == ts, Message.id > after_id),
            ))
        else:
            query = query.where(Message.created_at > ts)
    rows = (await db.execute(
        query.order_by(Message.created_at.asc(), Message.id.asc()).limit(100)
    )).scalars().all()
    return [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]
