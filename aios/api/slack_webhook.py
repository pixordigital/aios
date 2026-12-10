"""Slack webhook — inbound events from Slack app.

Routing: each Slack channel (a manager's or orchestrator's channel) maps to its
own ChannelConnection via config.slack_channel_id. With no match, falls back to
the first active Slack connection — which is the correct behaviour for DM-only
setups, since each person gets their own DM channel.
"""

import hashlib
import hmac
import json
import logging
import time
from urllib.parse import parse_qs

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from aios.config import settings
from aios.governance.security import record_auth_failure

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/slack", tags=["slack"])


def _verify_slack_signature(request: Request, body: bytes, secret: str = "") -> bool:
    """Verify Slack request signature.

    Falls back to the global setting when the connection has no secret of its own.
    """
    secret = secret or settings.slack_signing_secret
    if not secret:
        # Fail CLOSED. Returning True here meant any internet user could POST a
        # forged event_callback and inject messages into a tenant's agent. An
        # unconfigured webhook must reject, not authenticate everyone.
        raise HTTPException(
            503, "Slack signing secret not configured; refusing unauthenticated webhook"
        )

    timestamp = request.headers.get("x-slack-request-timestamp", "")
    sig = request.headers.get("x-slack-signature", "")

    if not timestamp or not sig:
        return False

    # Prevent replay attacks (5 min window)
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(time.time() - ts) > 300:
        logger.warning("Slack webhook timestamp too old")
        return False

    basestring = f"v0:{timestamp}:{body.decode()}"
    expected = "v0=" + hmac.new(
        secret.encode(), basestring.encode(), hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(expected, sig)


async def _find_connection(db, slack_channel_id: str = ""):
    """Route by Slack channel.

    Each team/manager 1:1 channel gets its own ChannelConnection with
    config.slack_channel_id set. Falls back to the first active Slack conn.
    """
    from sqlalchemy import select

    from aios.db.models import ChannelConnection

    result = await db.execute(
        select(ChannelConnection).where(
            ChannelConnection.channel_type == "slack",
            ChannelConnection.is_active == True,
        )
    )
    conns = result.scalars().all()
    if slack_channel_id:
        matches = []
        for c in conns:
            cfg = c.config or {}
            if isinstance(cfg, dict) and cfg.get("slack_channel_id") == slack_channel_id:
                matches.append(c)
        if matches:
            # Collab channels may have multiple connections (one per team).
            # Pick deterministically: prefer primary (no "__" in label), then
            # stable by label. Inbound goes to one team; outbound/reporting
            # uses per-team connections separately.
            matches.sort(key=lambda c: ("__" in (c.label or ""), c.label or ""))
            return matches[0]
    # No fallback to another tenant's connection. The previous `conns[0]` handed
    # an unmatched event to whichever tenant's row the database returned first;
    # the per-connection signature check downstream rejected it, but resolving
    # to a foreign row at all was the same defect class as the email `.first()`
    # bug. Unmatched events authenticate against the global secret and are
    # refused at the handler when no connection matches.
    return None


def _channel_id_of(event: dict) -> str:
    """Slack puts the channel in different places depending on the event type."""
    return event.get("channel") or (event.get("item", {}) or {}).get("channel", "")


def _founder_user_sync(rows):
    """Prefer an approver-role user; fall back to the org's earliest user.

    Authority is re-checked downstream by approvals._load_approval_or_404
    (admin role or founder), so a wrong pick fails closed with 403 there.
    """
    approvers = {"admin", "org_admin", "superadmin"}
    for u in rows:
        if str(getattr(u, "role", "") or "").strip().lower() in approvers:
            return u
    return rows[0] if rows else None


async def _decide_and_update(org_id: str, verb: str, action_id: str, token: str,
                             channel_id: str, ts: str, blocks) -> None:
    """Execute a Slack button decision via the approvals API path, then
    rewrite the message without that item's buttons.

    Runs as a background task: Slack requires ack <3s, and approve_action
    may dispatch slow side effects (gateway sends, job enqueues). Reusing
    approve_action/reject_action keeps authority checks, audit and the
    tool-specific post-approval dispatches identical to the dashboard.
    """
    import asyncio

    from sqlalchemy import select

    from aios.api.approvals import approve_action, reject_action
    from aios.core.meetings import decided_message_blocks, update_slack_message
    from aios.db.backend import get_db_backend
    from aios.db.engine import async_session
    from aios.db.models import User

    label = "⚠️ Decisão no Slack não aplicada — confira no painel"
    gen = get_db_backend()
    backend = await gen.__anext__()
    try:
        async with async_session() as sess:
            rows = (await sess.execute(
                select(User).where(User.org_id == org_id).order_by(User.created_at)
            )).scalars().all()
        founder = _founder_user_sync(rows)
        if founder is None:
            logger.warning("slack decide: no founder user for org=%s", org_id)
        else:
            try:
                if verb == "approve":
                    await approve_action(action_id, db=backend, user=founder)
                    label = "✅ Aprovado no Slack"
                else:
                    await reject_action(action_id, db=backend, user=founder)
                    label = "❌ Negado no Slack"
            except HTTPException as e:
                if e.status_code == 404:
                    label = "HITL já decidido (Slack ou painel)"
                logger.warning("slack decide %s action=%s -> HTTP %s",
                               verb, action_id, e.status_code)
    except Exception:
        logger.exception("slack decide failed action=%s", action_id)
    finally:
        try:
            await backend.close()
        except Exception:
            pass
    new_blocks = decided_message_blocks(blocks, action_id, label)
    await asyncio.to_thread(update_slack_message, token, channel_id, ts, new_blocks, label)


async def _handle_interactions(request: Request, raw_body: bytes,
                               background_tasks: BackgroundTasks) -> dict:
    """Slack block_actions: founder Approve/Deny buttons on report messages.

    Fail-closed identity gate: the clicker's Slack user id must equal the
    `slack_user_id` configured on that channel's AIOS connection (the
    founder's own Slack id, set at connection setup). Signature is verified
    with the connection's signing secret (global fallback), same as events.
    """
    form = parse_qs(raw_body.decode("utf-8", "replace"))
    payload_raw = (form.get("payload") or [None])[0]
    if not payload_raw:
        return {"status": "ok"}
    try:
        payload = json.loads(payload_raw)
    except (ValueError, TypeError):
        return {"status": "ok"}
    if payload.get("type") != "block_actions":
        return {"status": "ok"}

    actions = payload.get("actions") or []
    if not actions:
        return {"status": "ok"}
    verb, _, action_id = str(actions[0].get("value") or "").partition(":")
    if verb not in ("approve", "reject") or not action_id:
        return {"status": "ok"}

    channel_id = (payload.get("channel") or {}).get("id", "")
    message = payload.get("message") or {}
    clicker_id = (payload.get("user") or {}).get("id", "")

    from aios.db.backend import db_session

    async with db_session() as db:
        conn = await _find_connection(db, channel_id)
        conn_secret = (conn.config or {}).get("signing_secret", "") if conn else ""
        if not _verify_slack_signature(request, raw_body, conn_secret):
            logger.warning("Slack interaction signature verification failed")
            raise HTTPException(401, "Invalid signature")
        if not conn:
            logger.warning("Slack interaction: no connection for channel %s", channel_id)
            return {"status": "ok"}
        cfg = conn.config or {}
        founder_slack_id = str(cfg.get("slack_user_id") or "")
        if not founder_slack_id or clicker_id != founder_slack_id:
            logger.warning(
                "Slack interaction refused: clicker=%s configured_founder_set=%s channel=%s",
                clicker_id, bool(founder_slack_id), channel_id,
            )
            raise HTTPException(403, "Only the configured founder can decide here")
        org_id, token = conn.org_id, cfg.get("bot_token", "")
        ts, blocks = message.get("ts", ""), message.get("blocks") or []

    # Persisted ARQ job first (survives API restart); in-process background
    # task only as fallback when the queue is unreachable.
    try:
        from aios.tasks.queue import enqueue_job

        await enqueue_job(
            "aios.tasks.jobs.slack_decide_job", org_id=org_id, verb=verb,
            action_id=action_id, token=token, channel_id=channel_id, ts=ts, blocks=blocks)
    except Exception:
        logger.warning("slack decide enqueue failed; background fallback action=%s",
                       action_id, exc_info=True)
        background_tasks.add_task(
            _decide_and_update, org_id, verb, action_id, token, channel_id, ts, blocks)
    return {"status": "ok"}


@router.post("/webhook")
async def slack_webhook(request: Request, background_tasks: BackgroundTasks):
    """Receive Slack events → dispatch to agent."""
    raw_body = await request.body()

    # Slack button clicks arrive form-encoded (`payload={...}`), not JSON —
    # the Interactivity Request URL points at this same endpoint.
    if request.headers.get("content-type", "").startswith(
            "application/x-www-form-urlencoded"):
        return await _handle_interactions(request, raw_body, background_tasks)

    try:
        body = await request.json()
    except Exception:
        body = {}

    # URL verification challenge
    if body.get("type") == "url_verification":
        if not _verify_slack_signature(request, raw_body):
            logger.warning("Slack webhook signature verification failed")
            raise HTTPException(401, "Invalid signature")
        return {"challenge": body.get("challenge", "")}

    # Resolve the connection first: each one may carry its own signing secret.
    from aios.db.backend import db_session

    event = body.get("event", {}) if body.get("type") == "event_callback" else {}
    event_type = event.get("type", "")
    channel_id = _channel_id_of(event)

    async with db_session() as db:
        conn = await _find_connection(db, channel_id)
        conn_secret = (conn.config or {}).get("signing_secret", "") if conn else ""

        if not _verify_slack_signature(request, raw_body, conn_secret):
            if conn and conn.org_id:
                try:
                    await record_auth_failure(
                        db,
                        org_id=conn.org_id,
                        source="api.slack.webhook",
                        severity="medium",
                        actor_type="external",
                        payload={"reason": "invalid_signature", "channel_id": channel_id},
                    )
                    await db.commit()
                except Exception:
                    logger.debug("slack security event skipped", exc_info=True)
            logger.warning("Slack webhook signature verification failed")
            raise HTTPException(401, "Invalid signature")

        if not conn:
            logger.warning("Slack webhook: no active slack connection for channel %s", channel_id)
            return {"status": "ok"}

    if body.get("type") != "event_callback":
        return {"status": "ok"}

    from aios.core.dispatch import dispatch_inbound

    if event_type == "message" and not event.get("bot_id"):
        # User message — covers both message.channels and message.im (DMs)
        from aios.core.owner_notify import ack_notification
        await ack_notification(conn.org_id, "slack", channel_id)
        await dispatch_inbound(
            channel_type="slack",
            channel_connection_id=conn.id,
            conversation_id="",
            text=event.get("text", ""),
            user_id=event.get("user", ""),
            extra_data={
                "event": "message",
                "channel_id": channel_id,
                "team_id": event.get("team_id", ""),
                "ts": event.get("ts", ""),
                "thread_ts": event.get("thread_ts", ""),
            },
        )

    elif event_type == "app_mention":
        # Bot mentioned
        await dispatch_inbound(
            channel_type="slack",
            channel_connection_id=conn.id,
            conversation_id="",
            text=event.get("text", ""),
            user_id=event.get("user", ""),
            extra_data={
                "event": "app_mention",
                "channel_id": channel_id,
                "team_id": event.get("team_id", ""),
            },
        )

    elif event_type == "reaction_added":
        # Reaction added to message
        item = event.get("item", {})
        from aios.core.owner_notify import ack_notification
        await ack_notification(conn.org_id, "slack", channel_id)
        await dispatch_inbound(
            channel_type="slack",
            channel_connection_id=conn.id,
            conversation_id="",
            text=f"reaction:{event.get('reaction', '')}",
            user_id=event.get("user", ""),
            extra_data={
                "event": "reaction_added",
                "reaction": event.get("reaction", ""),
                "channel_id": channel_id,
                "message_ts": item.get("ts", ""),
            },
        )

    return {"status": "ok"}


@router.get("/webhook")
async def slack_webhook_verify():
    """Health check endpoint."""
    return {"status": "ok", "service": "slack-webhook"}
