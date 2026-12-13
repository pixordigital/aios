"""AIOS Meet core: LiveKit tokens, signed guest links, sessions + metering.

LiveKit access tokens are HS256 JWTs (iss=api_key, sub=identity, ``video``
grant, JSON ``metadata``) — hand-rolled with PyJWT (already a dependency), so
no livekit-api SDK is needed for minting. Webhooks use the same JWT plus a
``sha256`` claim over the raw body. Guest links reuse the schedule booking
pattern (HMAC over org+room with an expiry payload).

Sessions live in ``meeting_sessions`` (room_name is the join key); minutes
metering sums finished sessions + the live one's elapsed time — the sessions
table IS the meter, no parallel UsageRecord counter. Flush-only: callers own
the transaction (same rule as meet_link token refresh).
"""

import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select

logger = logging.getLogger(__name__)

TOKEN_TTL_SECONDS = 6 * 3600
MAX_GUEST_LINK_DAYS = 7


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _lk_cfg() -> tuple[str, str, str]:
    from aios.config import settings

    return (settings.livekit_url or "").rstrip("/"), settings.livekit_api_key or "", settings.livekit_api_secret or ""


def configured() -> bool:
    url, key, secret = _lk_cfg()
    return bool(url and key and secret)


def public_base() -> str:
    from aios.config import settings

    return ((settings.public_base_url or "") or (settings.app_url or "")).rstrip("/")


# --- signed guest links (schedule booking pattern) ---------------------------

def _guest_key(org_id: str, room: str) -> str:
    from aios.config import settings

    if settings.jwt_secret:
        return settings.jwt_secret
    if settings.encryption_key:
        return settings.encryption_key
    return f"meet:{org_id}:{room}"


def make_guest_token(org_id: str, room: str, exp_epoch: int) -> str:
    payload_raw = f"{room}|{org_id}|{int(exp_epoch)}"
    payload = base64.urlsafe_b64encode(payload_raw.encode()).decode().rstrip("=")
    sig = hmac.new(_guest_key(org_id, room).encode(), payload_raw.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{sig}"


def verify_guest_token(token: str, room: str) -> tuple[str, int] | None:
    """(org_id, exp) or None. Room is read from the signed payload."""
    try:
        payload_b64, sig = str(token).split(".", 1)
        raw = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)).decode()
        tok_room, org_id, exp_s = raw.rsplit("|", 2)
        exp = int(exp_s)
    except Exception:
        return None
    if tok_room != room:
        return None
    expected = hmac.new(_guest_key(org_id, room).encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return None
    if exp < int(time.time()):
        return None
    return org_id, exp


# --- Google identity (guest display name/email only, never org access) ------

def google_configured() -> bool:
    from aios.config import settings

    return bool((settings.google_client_id or "") and (settings.google_client_secret or "") and public_base())


def make_google_state(room: str, org_id: str, exp_epoch: int) -> str:
    payload_raw = f"google|{room}|{org_id}|{int(exp_epoch)}"
    payload = base64.urlsafe_b64encode(payload_raw.encode()).decode().rstrip("=")
    sig = hmac.new(_guest_key(org_id, room).encode(), payload_raw.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{sig}"


def verify_google_state(state: str, room: str) -> str | None:
    """org_id or None. Domain-separated from guest tokens by payload prefix."""
    try:
        payload_b64, sig = str(state).split(".", 1)
        raw = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)).decode()
        kind, tok_room, org_id, exp_s = raw.split("|", 3)
        exp = int(exp_s)
    except Exception:
        return None
    if kind != "google" or tok_room != room:
        return None
    expected = hmac.new(_guest_key(org_id, room).encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return None
    if exp < int(time.time()):
        return None
    return org_id


# --- LiveKit JWTs ------------------------------------------------------------

def mint_token(room: str, identity: str, name: str, role: str, org_id: str) -> str:
    import jwt as pyjwt

    _, key, secret = _lk_cfg()
    now = int(time.time())
    claims = {
        "iss": key,
        "sub": identity,
        "iat": now,
        "nbf": now,
        "exp": now + TOKEN_TTL_SECONDS,
        "jti": uuid4().hex,
        "video": {
            "room": room,
            "roomJoin": True,
            "canPublish": role != "viewer",
            "canSubscribe": True,
            "canPublishData": True,
            "canUpdateOwnMetadata": True,
        },
        "metadata": json.dumps({"org_id": org_id, "role": role, "name": name}, ensure_ascii=False),
        "name": name,
    }
    return pyjwt.encode(claims, secret, algorithm="HS256")


def decode_token(token: str) -> dict | None:
    """Verify a LiveKit JWT (our mint or a webhook Authorization header)."""
    import jwt as pyjwt

    url, key, secret = _lk_cfg()
    if not token or not secret:
        return None
    try:
        return pyjwt.decode(
            token, secret, algorithms=["HS256"], audience=None,
            options={"verify_aud": False},
        )
    except Exception:
        return None


def verify_webhook(body: bytes, auth_header: str) -> dict | None:
    payload = decode_token((auth_header or "").removeprefix("Bearer ").strip())
    if not payload:
        logger.warning("meet: webhook auth decode falhou (header vazio/expirado/assinatura)")
        return None
    expected = hashlib.sha256(body or b"").hexdigest()
    if not hmac.compare_digest(str(payload.get("sha256", "")), expected):
        logger.warning("meet: webhook sha256 mismatch (iss=%s)", payload.get("iss"))
        return None
    return payload


def metadata_of(payload: dict) -> dict:
    try:
        return json.loads(payload.get("metadata") or "{}")
    except Exception:
        return {}


# --- sessions ----------------------------------------------------------------

def new_room_name() -> str:
    return f"aios-{uuid4().hex[:16]}"


async def get_session(db, room: str):
    from aios.db.models import MeetingSession

    return (await db.execute(select(MeetingSession).where(MeetingSession.room_name == room))).scalars().first()


async def get_or_create_session(db, org_id: str, room: str, title: str = "", calendar_event_id: str | None = None):
    from aios.db.models import MeetingSession

    sess = await get_session(db, room)
    if sess is None:
        sess = MeetingSession(
            org_id=org_id, room_name=room, title=(title or "")[:255],
            calendar_event_id=calendar_event_id or None, status="scheduled",
        )
        db.add(sess)
        await db.flush()
    elif calendar_event_id and not sess.calendar_event_id:
        sess.calendar_event_id = calendar_event_id
        await db.flush()
    return sess


async def create_aios_meeting_url(db, org_id: str, *, summary: str = "", end_at: datetime | None = None) -> tuple[str, str]:
    """(url, "aios_meet" | "aios_meet_failed"). Never raises."""
    try:
        base = public_base()
        if not configured() or not base:
            return "", "aios_meet_failed"
        room = new_room_name()
        await get_or_create_session(db, org_id, room, title=summary)
        exp = int(time.time()) + MAX_GUEST_LINK_DAYS * 86400
        if end_at is not None:
            end_epoch = int(end_at.timestamp()) if end_at.tzinfo else int(end_at.replace(tzinfo=timezone.utc).timestamp())
            exp = max(exp if exp < end_epoch else end_epoch + 2 * 3600, int(time.time()) + 3600)
            exp = min(exp, int(time.time()) + MAX_GUEST_LINK_DAYS * 86400)
        token = make_guest_token(org_id, room, exp)
        return f"{base}/meet/{room}?t={token}", "aios_meet"
    except Exception:
        logger.warning("meet: create_aios_meeting_url failed for org %s", org_id, exc_info=True)
        return "", "aios_meet_failed"


def dashboard_meeting_url(room: str) -> str:
    """Login-required dashboard URL for an existing room (pixor-gated by callers)."""
    return f"{public_base()}/dashboard/meet/{room}"


# --- metering / plan gate ------------------------------------------------------

def mint_room_guest_link(org_id: str, room: str, ttl_seconds: int = 12 * 3600) -> str:
    """Fresh signed guest URL for an EXISTING room (in-call/preview copy)."""
    base = public_base()
    if not base:
        return ""
    token = make_guest_token(org_id, room, int(time.time()) + ttl_seconds)
    return f"{base}/meet/{room}?t={token}"


def zoom_dialin_text(join_url: str) -> str:
    import re as _re

    m = _re.search(r"/j/(\d+)", join_url or "")
    mid = m.group(1) if m else ""
    base = "📞 Por telefone (Zoom): ligue para um número do Brasil em zoom.us/dial-in"
    return base + (f" e digite o ID {mid}." if mid else ".")


async def _set_event_meeting_fields(db, org_id: str, event_id: str, *, url: str) -> None:
    from aios.core.schedule_service import get_event, update_event

    ev = await get_event(db, org_id, event_id)
    if ev is not None:
        await update_event(db, org_id, event_id, meeting_url=url)


async def _append_event_description(db, org_id: str, event_id: str, suffix: str) -> None:
    from aios.core.schedule_service import get_event, update_event

    ev = await get_event(db, org_id, event_id)
    if ev is None:
        return
    cur = ev.description or ""
    marker = suffix.split(":")[0].strip()
    if marker and marker in cur:
        return
    await update_event(db, org_id, event_id, description=(cur.rstrip() + "\n\n" + suffix).strip()[:4000])


def _meeting_result(provider: str, url: str = "", room: str = "", dial_in_text: str = "") -> dict:
    """Normalized meeting result with honest capability flags.

    Only aios_meet rooms can be joined inside AIOS (LiveKit). google_meet /
    zoom / jitsi are native-only: no public media API exists to bridge into
    them, so guests join the native app (an AIOS room is joined separately,
    in-browser).
    """
    provider = (provider or "none").strip().lower()
    base = provider.removesuffix("_failed")
    native_only = base in {"google_meet", "zoom", "jitsi", "custom"}
    can_join = base == "aios_meet" and bool(url)
    expires_at = None
    if "/meet/" in (url or ""):
        room = room or url.split("/meet/")[1].split("?")[0].split("&")[0]
        token = url.split("?t=", 1)[1].split("&")[0] if "?t=" in url else ""
        verified = verify_guest_token(token, room) if token else None
        if verified:
            expires_at = datetime.fromtimestamp(verified[1], timezone.utc).isoformat()
            if base == "custom":
                native_only, can_join = False, True
    return {
        "url": url or "",
        "provider": provider,
        "room": room or "",
        "dial_in_text": dial_in_text or "",
        "native_only": native_only,
        "can_join_in_aios": can_join,
        "expires_at": expires_at,
    }


async def org_can_create_meet_links(db, org_id: str) -> bool:
    """Only the pixor org creates meeting links (public guest or dashboard).

    Every other org books through pixor's personal assistant
    (request_owner_time) and joins AIOS Meet via the guest link minted
    when the owner accepts — they never mint links themselves.
    """
    try:
        from aios.db.models import Organization, is_pixor_slug

        org = await db.get(Organization, str(org_id))
        return bool(org and is_pixor_slug(org.slug))
    except Exception:
        return False


async def _create_link_normalized(db, org_id: str, *, title: str = "", event_id: str | None = None, end_at: datetime | None = None, provider: str = "", existing_url: str = "", start_at: datetime | None = None, timezone_name: str = "America/Sao_Paulo") -> dict:
    if existing_url:
        dial = zoom_dialin_text(existing_url) if "zoom" in existing_url else ""
        return _meeting_result("custom", url=existing_url, dial_in_text=dial)
    if not await org_can_create_meet_links(db, org_id):
        return _meeting_result("pixor_only")
    provider = (provider or "").strip().lower()
    if provider and provider != "aios_meet":
        from datetime import timedelta

        _end = end_at or (_utcnow_naive() + timedelta(minutes=30))
        _start = start_at or (_end - timedelta(minutes=30))
        if provider == "google_meet":
            from aios.core.meet_link import create_google_meet_link_full

            try:
                url, phone_text = await create_google_meet_link_full(
                    db, org_id, summary=title, start_at=_start, end_at=_end,
                    timezone_name=timezone_name,
                )
            except Exception:
                logger.warning("meet: google_meet full falhou org=%s", org_id, exc_info=True)
                return _meeting_result("google_meet_failed")
            if url and event_id:
                await _set_event_meeting_fields(db, org_id, event_id, url=url)
                if phone_text:
                    await _append_event_description(
                        db, org_id, event_id,
                        f"📞 Entrar por telefone (Google Meet): {phone_text} — disque o número e o PIN seguido de #.",
                    )
            return _meeting_result(
                "google_meet" if url else "google_meet_failed", url=url,
                dial_in_text=phone_text if url else "",
            )
        from aios.core.meet_link import resolve_meeting_url

        url, used = await resolve_meeting_url(
            db, org_id, summary=title, start_at=_start, end_at=_end,
            timezone_name=timezone_name, provider_override=provider,
        )
        dial = zoom_dialin_text(url) if used == "zoom" and url else ""
        if url and event_id:
            await _set_event_meeting_fields(db, org_id, event_id, url=url)
            if used == "zoom":
                await _append_event_description(db, org_id, event_id, dial)
        return _meeting_result(used, url=url, dial_in_text=dial)
    url, used = await create_aios_meeting_url(db, org_id, summary=title, end_at=end_at)
    if not url:
        return _meeting_result(used)
    room = url.split("/meet/")[1].split("?")[0]
    if event_id:
        await get_or_create_session(db, org_id, room, title=title, calendar_event_id=event_id)
        from aios.core.schedule_service import update_event

        await update_event(db, org_id, event_id, meeting_url=url)
    return _meeting_result(used, url=url, room=room)


async def create_link_for_event(db, org_id: str, *, title: str = "", event_id: str | None = None, end_at: datetime | None = None, provider: str = "", existing_url: str = "") -> tuple[str, str, str]:
    """(url, room, provider). With event_id: links session + writes meeting_url.

    Shared by the member API (POST /api/meet/links) and the meet_create_link
    agent tool. Flush-only; caller commits. Legacy shape — prefer
    create_meeting_unified for the normalized result.
    """
    result = await _create_link_normalized(
        db, org_id, title=title, event_id=event_id, end_at=end_at,
        provider=provider, existing_url=existing_url,
    )
    return result["url"], result["room"], result["provider"]


async def create_meeting_unified(db, org_id: str, *, title: str = "", event_id: str | None = None, end_at: datetime | None = None, provider: str = "", existing_url: str = "", start_at: datetime | None = None, timezone_name: str = "America/Sao_Paulo") -> dict:
    """One facade across providers (aios_meet/google_meet/zoom/jitsi).

    Returns {url, provider, room, dial_in_text, native_only,
    can_join_in_aios, expires_at}; provider failures fail clean
    (url "", provider "<p>_failed") and never raise. Existing URL wins;
    explicit provider wins; empty provider keeps create_link_for_event's
    aios_meet default. Flush-only; caller commits.
    """
    return await _create_link_normalized(
        db, org_id, title=title, event_id=event_id, end_at=end_at,
        provider=provider, existing_url=existing_url, start_at=start_at,
        timezone_name=timezone_name,
    )

async def month_meeting_seconds(db, org_id: str) -> int:
    from aios.db.models import MeetingSession

    now = _utcnow_naive()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    finished = await db.execute(
        select(func.coalesce(func.sum(MeetingSession.duration_seconds), 0)).where(
            MeetingSession.org_id == org_id,
            MeetingSession.status == "ended",
            MeetingSession.started_at >= month_start,
        )
    )
    total = int(finished.scalar() or 0)
    live = (await db.execute(
        select(MeetingSession.started_at).where(
            MeetingSession.org_id == org_id, MeetingSession.status == "live",
            MeetingSession.started_at >= month_start,
        )
    )).scalars().all()
    for started in live:
        if started:
            total += max(0, int((now - started).total_seconds()))
    return total


async def check_meeting_allowed(db, org_id: str) -> tuple[bool, str]:
    """Plan minutes gate, checked at token mint (before anyone joins)."""
    from aios.config import settings
    from aios.core.limits import _plan_limit
    from aios.db.models import Organization

    if settings.internal_mode:
        return True, ""
    org = await db.get(Organization, org_id)
    if org is None:
        return False, "Organization not found"
    if (org.extra_data or {}).get("unlimited"):
        return True, ""
    limit_min = _plan_limit(org, "max_meeting_minutes_month")
    if not isinstance(limit_min, (int, float)):
        return True, ""
    used = await month_meeting_seconds(db, org_id)
    if used >= int(limit_min) * 60:
        return False, f"Limite mensal de reuniões do plano atingido ({int(limit_min)} min/mês)"
    return True, ""


async def org_has_live_session(db, org_id: str, exclude_room: str = "") -> bool:
    from aios.db.models import MeetingSession

    row = (await db.execute(
        select(MeetingSession.room_name).where(
            MeetingSession.org_id == org_id, MeetingSession.status == "live",
            MeetingSession.room_name != exclude_room,
        ).limit(1)
    )).scalars().first()
    return row is not None


STALE_LIVE_HOURS = 6


async def expire_stale_live(db, org_id: str, max_hours: int = STALE_LIVE_HOURS) -> int:
    """End sessions stuck 'live' (bot died with an app restart mid-meeting).

    Flush-only, best-effort: returns how many were ended, never raises.
    """
    try:
        from datetime import timedelta

        from aios.db.models import MeetingSession

        cutoff = _utcnow_naive() - timedelta(hours=max_hours)
        rows = (await db.execute(
            select(MeetingSession).where(
                MeetingSession.org_id == org_id, MeetingSession.status == "live",
                MeetingSession.started_at < cutoff,
            )
        )).scalars().all()
        now = _utcnow_naive()
        for sess in rows:
            start = sess.started_at or now
            sess.status = "ended"
            sess.ended_at = now
            sess.duration_seconds = max(0, int((now - start).total_seconds()))
        if rows:
            await db.flush()
        return len(rows)
    except Exception:
        logger.warning("meet: expire_stale_live falhou org=%s", org_id, exc_info=True)
        return 0


async def delete_room(room: str) -> bool:
    """Delete a LiveKit room via Twirp (internal URL, signed JWT). Best-effort."""
    try:
        import httpx
        import jwt as pyjwt

        from aios.config import settings

        internal = (settings.livekit_internal_url or settings.livekit_url or "").replace("wss://", "https://").replace("ws://", "http://").rstrip("/")
        if not internal or not settings.livekit_api_secret:
            return False
        body = json.dumps({"room": room}).encode()
        now = int(time.time())
        claims = {
            "iss": settings.livekit_api_key, "sub": "", "iat": now, "exp": now + 300,
            "sha256": hashlib.sha256(body).hexdigest(), "jti": uuid4().hex,
            "video": {"roomAdmin": True, "roomCreate": True, "roomList": True, "roomJoin": True},
        }
        tok = pyjwt.encode(claims, settings.livekit_api_secret, algorithm="HS256")
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{internal}/twirp/livekit.RoomService/DeleteRoom", content=body,
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            )
        return resp.status_code < 300 or resp.status_code == 404
    except Exception:
        logger.warning("meet: delete_room falhou sala=%s", room, exc_info=True)
        return False
