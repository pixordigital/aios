"""Google Meet link generation via the Calendar API temp-event pattern.

Meet REST ``spaces.create`` is Workspace-only, so instead we create a
throwaway event on the connected Google calendar with a ``hangoutsMeet``
conference request, read back its ``hangoutLink``, then delete the temp
event. The Meet link stays valid after the event is deleted.

Tokens live in the org's ``extra_data``: access/refresh encrypted in
``_secrets_enc``, expiry + connected email in the plain ``secrets`` dict
(same split the old Google Calendar OAuth block used).

``get_valid_access_token`` flushes refreshed tokens but never commits —
the caller owns the transaction (the calendar tools commit via their
``_db_session`` context manager, so refreshed tokens persist there).
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from aios.core.org_settings import get_org_secret

logger = logging.getLogger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"
CALENDAR_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
_REFRESH_SKEW_SEC = 60


class MeetLinkError(Exception):
    """Any failure to mint a Google Meet link (no token, HTTP error, ...)."""


def _client_creds(org_extra) -> tuple[str, str]:
    from aios.config import settings

    client_id = settings.google_client_id or get_org_secret(org_extra, "google_client_id") or ""
    client_secret = settings.google_client_secret or get_org_secret(org_extra, "google_client_secret") or ""
    return client_id, client_secret


async def _load_org(db, org_id):
    from aios.db.models import Organization

    try:
        return await db.get(Organization, org_id)
    except Exception:
        logger.debug("meet_link: org load failed for %s", org_id, exc_info=True)
        return None


def _expiry_ts(org_extra, prefix: str = "google_meet") -> int:
    raw = get_org_secret(org_extra, f"{prefix}_token_expiry")
    try:
        return int(float(raw)) if raw else 0
    except (TypeError, ValueError):
        return 0


async def _persist_tokens(db, org, access_token: str, refresh_token: str | None, expires_in, prefix: str = "google_meet") -> None:
    """Store refreshed tokens on the org row. Flush only — caller commits."""
    from aios.core.secrets import encrypt_secret

    extra = dict(org.extra_data) if isinstance(org.extra_data, dict) else {}
    enc = dict(extra.get("_secrets_enc")) if isinstance(extra.get("_secrets_enc"), dict) else {}
    enc[f"{prefix}_access_token"] = encrypt_secret(access_token)
    if refresh_token:
        enc[f"{prefix}_refresh_token"] = encrypt_secret(refresh_token)
    extra["_secrets_enc"] = enc
    secrets = dict(extra.get("secrets")) if isinstance(extra.get("secrets"), dict) else {}
    try:
        ttl = int(expires_in)
    except (TypeError, ValueError):
        ttl = 3600
    secrets[f"{prefix}_token_expiry"] = str(int(time.time()) + ttl)
    extra["secrets"] = secrets
    org.extra_data = extra
    await db.flush()


async def get_valid_access_token(db, org_id, *, force_refresh: bool = False, prefix: str = "google_meet") -> str | None:
    """Org's Google access token, refreshed when expired/expiring.

    Returns None when there is no usable token (never connected, or the
    refresh token is gone/rejected). Refreshed tokens are flushed to the
    org row; the caller commits. ``force_refresh`` skips the cached token
    (used after a 401 from Google). ``prefix`` selects the secret set
    (``google_meet`` or ``google_gmail``) so Meet and Gmail tokens stay
    separate grants.
    """
    org = await _load_org(db, org_id)
    if org is None:
        return None
    extra = org.extra_data if isinstance(org.extra_data, dict) else {}
    access = get_org_secret(extra, f"{prefix}_access_token")
    if access and not force_refresh and _expiry_ts(extra, prefix) - int(time.time()) > _REFRESH_SKEW_SEC:
        return access
    refresh_token = get_org_secret(extra, f"{prefix}_refresh_token")
    if not refresh_token:
        return None
    client_id, client_secret = _client_creds(extra)
    if not client_id or not client_secret:
        logger.warning("meet_link: Google client id/secret não configurados")
        return None
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                },
                headers={"Accept": "application/json"},
            )
            data = resp.json()
    except Exception:
        logger.warning("meet_link: token refresh falhou", exc_info=True)
        return None
    new_access = data.get("access_token")
    if not new_access:
        logger.warning("meet_link: refresh sem access_token: %s", data.get("error"))
        return None
    await _persist_tokens(db, org, new_access, data.get("refresh_token"), data.get("expires_in", 3600), prefix)
    return new_access


def _rfc3339(dt: datetime, timezone_name: str) -> str:
    """ISO-8601 with offset. Naive input is wall-time in ``timezone_name``."""
    if dt.tzinfo is None:
        try:
            from zoneinfo import ZoneInfo

            dt = dt.replace(tzinfo=ZoneInfo(timezone_name or "America/Sao_Paulo"))
        except Exception:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


async def _create_temp_event(client, token: str, start_at: datetime, end_at: datetime, timezone_name: str):
    body = {
        "summary": "AIOS meeting (temp)",
        "start": {"dateTime": _rfc3339(start_at, timezone_name)},
        "end": {"dateTime": _rfc3339(end_at, timezone_name)},
        "conferenceData": {
            "createRequest": {
                "requestId": str(uuid4()),
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        },
    }
    resp = await client.post(
        CALENDAR_EVENTS_URL,
        params={"conferenceDataVersion": "1", "sendUpdates": "none"},
        json=body,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    if resp.status_code >= 400:
        raise MeetLinkError(f"google calendar events.create http {resp.status_code}")
    data = resp.json()
    entry_points = ((data.get("conferenceData") or {}).get("entryPoints") or [])
    return data.get("id", ""), data.get("hangoutLink") or "", entry_points


async def _delete_temp_event(client, token: str, event_id: str) -> None:
    if not event_id:
        return
    try:
        await client.delete(
            f"{CALENDAR_EVENTS_URL}/{event_id}",
            params={"sendUpdates": "none"},
            headers={"Authorization": f"Bearer {token}"},
        )
    except Exception:
        logger.warning("meet_link: falha ao apagar evento temp %s", event_id, exc_info=True)


async def create_google_meet_link_full(
    db,
    org_id,
    *,
    summary: str = "",
    start_at: datetime,
    end_at: datetime,
    timezone_name: str = "America/Sao_Paulo",
) -> tuple[str, str]:
    """(link, phone_text) via temp calendar event (created then deleted).

    phone_text is the PSTN dial-in line ("+1-... PIN 1234567890") when Google
    returns PHONE entryPoints (dial-in enabled on the account), else "".
    ``summary`` accepted for callers; temp event uses placeholder summary.
    Raises MeetLinkError on any failure.
    """
    token = await get_valid_access_token(db, org_id)
    if not token:
        raise MeetLinkError("google_meet não conectado para esta organização")

    async def _mint_once(tok: str) -> tuple[str, list]:
        created_ids: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                event_id, link, entry_points = await _create_temp_event(client, tok, start_at, end_at, timezone_name)
                if event_id:
                    created_ids.append(event_id)
                if not link:
                    # hangoutLink generation is async on Google's side — retry once.
                    await asyncio.sleep(1)
                    event_id, link, entry_points2 = await _create_temp_event(client, tok, start_at, end_at, timezone_name)
                    if entry_points2:
                        entry_points = entry_points2
                    if event_id:
                        created_ids.append(event_id)
                for eid in created_ids:
                    await _delete_temp_event(client, tok, eid)
                created_ids.clear()
                return link, entry_points
        finally:
            # Temp cleanup even when minting raised mid-way (no orphan events).
            if created_ids:
                async with httpx.AsyncClient(timeout=20) as client:
                    for eid in created_ids:
                        await _delete_temp_event(client, tok, eid)

    try:
        link, entry_points = await _mint_once(token)
    except MeetLinkError as e:
        if "http 401" not in str(e):
            raise
        # Cached token rejected by Google — force one refresh and retry once.
        logger.warning("meet_link: http 401 ao criar evento temp; forçando refresh")
        token2 = await get_valid_access_token(db, org_id, force_refresh=True)
        if not token2 or token2 == token:
            raise
        try:
            link, entry_points = await _mint_once(token2)
        except MeetLinkError:
            raise
    except Exception as e:
        raise MeetLinkError(f"falha ao criar link do Google Meet: {e}") from e
    if not link:
        raise MeetLinkError("google calendar não retornou hangoutLink")
    return link, _phone_text(entry_points)


def _phone_text(entry_points: list) -> str:
    """PSTN dial-in line from conferenceData entryPoints (PHONE type)."""
    parts: list[str] = []
    for ep in entry_points or []:
        if not isinstance(ep, dict):
            continue
        uri = str(ep.get("uri") or ep.get("phoneNumber") or "")
        if ep.get("entryPointType") not in (None, "PHONE") and not uri.startswith("tel:"):
            continue
        number = uri.removeprefix("tel:").strip()
        if not number:
            continue
        pin = str(ep.get("accessCode") or ep.get("pin") or "").strip()
        parts.append(f"{number} (PIN {pin})" if pin else number)
    return "; ".join(parts[:3])


async def create_google_meet_link(
    db,
    org_id,
    *,
    summary: str = "",
    start_at: datetime,
    end_at: datetime,
    timezone_name: str = "America/Sao_Paulo",
) -> str:
    link, _phone = await create_google_meet_link_full(
        db, org_id, summary=summary, start_at=start_at, end_at=end_at,
        timezone_name=timezone_name,
    )
    return link


async def create_zoom_link(*, summary: str = "") -> str:
    """Zoom instant meeting join_url via Server-to-Server OAuth. Raises on failure."""
    import base64 as _b64

    from aios.config import settings

    if not (settings.zoom_account_id and settings.zoom_client_id and settings.zoom_client_secret):
        raise MeetLinkError("zoom não configurado")
    basic = _b64.b64encode(f"{settings.zoom_client_id}:{settings.zoom_client_secret}".encode()).decode()
    async with httpx.AsyncClient(timeout=20) as client:
        tok_resp = await client.post(
            "https://zoom.us/oauth/token",
            params={"grant_type": "account_credentials", "account_id": settings.zoom_account_id},
            headers={"Authorization": f"Basic {basic}"},
        )
        tok_data = tok_resp.json() if tok_resp.status_code < 400 else {}
        access = tok_data.get("access_token") or ""
        if not access:
            raise MeetLinkError(f"zoom oauth http {tok_resp.status_code}")
        meet_resp = await client.post(
            "https://api.zoom.us/v2/users/me/meetings",
            headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json"},
            json={"topic": (summary or "AIOS meeting")[:200], "type": 1,
                  "settings": {"join_before_host": True}},
        )
        data = meet_resp.json() if meet_resp.status_code < 400 else {}
        join_url = data.get("join_url") or ""
        if not join_url:
            raise MeetLinkError(f"zoom create http {meet_resp.status_code}")
        return join_url


async def meet_status(db, org_id) -> dict:
    """Connection diagnostics for Settings/smoke checks. Never leaks tokens."""
    org = await _load_org(db, org_id)
    if org is None:
        return {"connected": False, "provider": "none", "email": "", "expires_at": None}
    extra = org.extra_data if isinstance(org.extra_data, dict) else {}
    provider = (get_org_secret(extra, "meeting_provider") or "none").strip().lower()
    connected = bool(
        get_org_secret(extra, "google_meet_refresh_token")
        or get_org_secret(extra, "google_meet_access_token")
    )
    expiry = _expiry_ts(extra)
    return {
        "connected": connected,
        "provider": provider,
        "email": get_org_secret(extra, "google_meet_email") or "",
        "expires_at": datetime.fromtimestamp(expiry, timezone.utc).isoformat() if expiry else None,
    }


async def resolve_meeting_url(
    db,
    org_id,
    *,
    existing_url: str = "",
    summary: str = "",
    start_at: datetime,
    end_at: datetime,
    timezone_name: str = "America/Sao_Paulo",
    provider_override: str = "",
) -> tuple[str, str]:
    """(url, provider_used). Existing URL always wins; never raises.

    provider_used: "custom" | "google_meet" | "google_meet_failed" |
    "zoom" | "zoom_failed" |
    "aios_meet" | "aios_meet_failed" | "jitsi" | "none".
    """
    if existing_url:
        return existing_url, "custom"
    if provider_override:
        provider = provider_override.strip().lower()
        org = await _load_org(db, org_id)
        return await _resolve_with_provider(
            db, org_id, org, provider, summary=summary,
            start_at=start_at, end_at=end_at, timezone_name=timezone_name,
        )
    org = await _load_org(db, org_id)
    if org is None:
        return "", "none"
    extra = org.extra_data if isinstance(org.extra_data, dict) else {}
    provider = (get_org_secret(extra, "meeting_provider") or "none").strip().lower()
    return await _resolve_with_provider(
        db, org_id, org, provider, summary=summary,
        start_at=start_at, end_at=end_at, timezone_name=timezone_name,
    )


async def _resolve_with_provider(db, org_id, org, provider: str, *, summary: str = "", start_at=None, end_at=None, timezone_name: str = "America/Sao_Paulo") -> tuple[str, str]:
    """Provider dispatch shared by org-default and per-event override paths."""
    if org is None:
        return "", "none"
    if provider == "google_meet":
        try:
            link = await create_google_meet_link(
                db, org_id, summary=summary, start_at=start_at, end_at=end_at,
                timezone_name=timezone_name,
            )
            return link, "google_meet"
        except MeetLinkError:
            logger.warning("meet_link: google_meet falhou para org %s", org_id)
            return "", "google_meet_failed"
    if provider == "zoom":
        try:
            return await create_zoom_link(summary=summary), "zoom"
        except Exception:
            logger.warning("meet_link: zoom falhou para org %s", org_id)
            return "", "zoom_failed"
    if provider == "aios_meet":
        try:
            from aios.core.meet import create_aios_meeting_url

            return await create_aios_meeting_url(db, org_id, summary=summary, end_at=end_at)
        except Exception:
            logger.warning("meet_link: aios_meet falhou para org %s", org_id)
            return "", "aios_meet_failed"
    if provider == "jitsi":
        return f"https://meet.jit.si/aios-{uuid4().hex[:16]}", "jitsi"
    return "", "none"
