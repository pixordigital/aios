"""Async job definitions for ARQ worker.

Each top-level function is a job ARQ can execute.
Registered in FUNCTIONS list for the worker to discover.
"""

import asyncio
import hashlib
import json
import logging
import uuid

from aios.core.delivery import deliver_message

logger = logging.getLogger(__name__)


_INBOUND_MAX_RETRIES = 3
_INBOUND_BASE_DELAY_S = 5.0
_INBOUND_LOCK_TTL_S = 660  # > worker job_timeout (600): the lease must outlive the turn
_INBOUND_LOCK_DEFER_S = 5
_INBOUND_LOCK_MAX_WAITS = 150  # 750s > job_timeout, so a queued message outlives the holder


def _inbound_lock_key(
    channel_connection_id: str, contact: str, conversation_id: str, extra: dict
) -> str:
    identity = (
        contact
        or conversation_id
        or extra.get("msg_id")
        or extra.get("message_id")
        or uuid.uuid4().hex
    )
    raw = f"{channel_connection_id}:{identity}".encode("utf-8")
    return "aios:inbound:lock:" + hashlib.sha256(raw).hexdigest()[:32]


async def process_inbound(
    ctx,
    channel_type: str,
    channel_connection_id: str,
    conversation_id: str,
    text: str,
    user_id: str = "",
    extra_data: str = "{}",
    attempt: int = 1,
    lock_wait: int = 0,
):
    """Process an inbound message from any channel, with retry + DLQ.

    Runs in ARQ worker: finds agent, runs it, sends reply via channel.
    Transient failures re-enqueue with backoff; after max attempts the
    message lands in the dead-letter queue.
    """
    try:
        extra = json.loads(extra_data) if isinstance(extra_data, str) else extra_data
    except (json.JSONDecodeError, TypeError):
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    contact = extra.get("from_number") or extra.get("email") or user_id or ""
    lock_key = _inbound_lock_key(channel_connection_id, contact, conversation_id, extra)
    owner = uuid.uuid4().hex

    pool = None
    acquired = True
    try:
        from aios.tasks.queue import acquire_lease, get_redis_pool, release_lease

        pool = await get_redis_pool()
        acquired = await acquire_lease(pool, lock_key, owner, _INBOUND_LOCK_TTL_S)
    except Exception:
        logger.warning("process_inbound: Redis lease unavailable, processing unlocked")
        release_lease = None

    wait_count = int(lock_wait or 0)
    if not acquired:
        if wait_count >= _INBOUND_LOCK_MAX_WAITS:
            from aios.core.dead_letter import write_dlq

            await write_dlq(
                direction="inbound",
                channel_type=channel_type,
                job_name="aios.tasks.jobs.process_inbound",
                payload={
                    "args": [channel_type, channel_connection_id, conversation_id, text, user_id, extra_data],
                    "kwargs": {},
                },
                error=f"inbound lock wait exhausted after {wait_count} defers",
                channel_connection_id=channel_connection_id,
                conversation_id=conversation_id or None,
            )
            return
        logger.info("process_inbound: thread busy, deferring %s", lock_key)
        await pool.enqueue_job(
            "aios.tasks.jobs.process_inbound",
            channel_type, channel_connection_id, conversation_id, text, user_id, extra_data,
            attempt, wait_count + 1,
            _defer_by=_INBOUND_LOCK_DEFER_S,
        )
        return

    try:
        await _process_inbound_once(
            ctx, channel_type, channel_connection_id, conversation_id, text, user_id, extra_data
        )
    except Exception as exc:
        logger.warning("process_inbound attempt %d/%d failed for %s/%s: %s",
                       attempt, _INBOUND_MAX_RETRIES, channel_type, conversation_id[:8], exc)
        if attempt < _INBOUND_MAX_RETRIES:
            from aios.tasks.queue import get_redis_pool
            retry_pool = pool or await get_redis_pool()
            await retry_pool.enqueue_job(
                "aios.tasks.jobs.process_inbound",
                channel_type, channel_connection_id, conversation_id, text, user_id, extra_data,
                attempt + 1,
                _defer_by=_INBOUND_BASE_DELAY_S * (2 ** (attempt - 1)),
            )
        else:
            from aios.core.dead_letter import write_dlq
            await write_dlq(
                direction="inbound",
                channel_type=channel_type,
                job_name="aios.tasks.jobs.process_inbound",
                payload={
                    "args": [channel_type, channel_connection_id, conversation_id, text, user_id, extra_data],
                    "kwargs": {},
                },
                error=str(exc),
                channel_connection_id=channel_connection_id,
                conversation_id=conversation_id or None,
            )
            logger.error("DLQ: inbound %s/%s failed after %d attempts",
                         channel_type, conversation_id[:8], _INBOUND_MAX_RETRIES)
    finally:
        if pool is not None and release_lease is not None:
            try:
                await release_lease(pool, lock_key, owner)
            except Exception:
                logger.warning("process_inbound: could not release lease %s", lock_key)


def _reply_meta(agent_or_team) -> dict:
    """Message insert fields for a reply.

    messages.agent_id is a FK to agents.id, so a Team must not be written there
    — that raised ForeignKeyViolationError on every team-bound channel. The team
    id goes in extra_data instead.
    """
    from aios.db.models import Team as _Team

    if isinstance(agent_or_team, _Team):
        return {"agent_id": None, "extra_data": {"team_id": agent_or_team.id}}
    return {"agent_id": agent_or_team.id, "extra_data": {}}


# Public web chat (unauthenticated homepage widget): the agent may only
# converse + capture the lead + escalate. Everything else (shell, files,
# sends, deploys) stays unreachable from a guest cookie.
# Conversation-only by design: CRM capture, follow-up scheduling, owner
# notify and the first WhatsApp are all done server-side by the backstop
# below. Agent tools reachable from a guest cookie must never HITL-block
# (notify_human/send_whatsapp pending approvals stall the reply) or leak.
PUBLIC_ALLOW = {
    "read_skill", "web_search", "current_datetime",
    # Meeting requests from the website: creates a PENDING request only
    # (owner decides later via PA triage), availability result carries
    # free/busy + alternative times, never event titles or owner data.
    "request_owner_time",
}


# Marketing section ids the public widget may report (revalidated here —
# jobs is the trust boundary; never pass the raw client string downstream).
SECTION_ALLOWLIST = {
    "hero", "agentes", "customizacao", "suite-arvo", "knowledge", "features",
    "channels", "governanca", "calculadora", "planos", "final",
}


def _apply_public_allowlist(runtime, extra) -> None:
    if (extra or {}).get("source") != "public_web":
        return
    cur = getattr(runtime, "_allowed_tools", "__all__")
    runtime._allowed_tools = (
        set(PUBLIC_ALLOW) if cur == "__all__" else (set(cur) & PUBLIC_ALLOW)
    )


def _guest_actor_id(extra, user_id) -> str:
    """Public-web guests have no seat; their guest id is the tool actor so
    meeting requests can store a return address for the confirmation."""
    if (extra or {}).get("source") == "public_web":
        return str(user_id or "")
    return ""


def _public_section(extra) -> str | None:
    """Validated marketing section from public_web extra_data, else None."""
    value = extra.get("section") if isinstance(extra, dict) else None
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if value in SECTION_ALLOWLIST else None


async def _inject_public_section(runtime, extra, conv_id) -> None:
    section = _public_section(extra)
    if not section or runtime is None:
        return
    try:
        await runtime.memory.add(
            conv_id, "system", f"[seção atual do site: {section}]"
        )
        from aios.core.context_manager import context_manager

        agent = getattr(runtime, "agent", None)
        context_manager.drop(conv_id, getattr(agent, "id", "") or "")
    except Exception:
        logger.warning(
            "public_web section inject failed conv=%s section=%s",
            conv_id, section, exc_info=True,
        )


def _extract_br_phone(text: str) -> str | None:
    """First BR phone in free text, normalized to digits with 55 prefix."""
    import re

    for match in re.finditer(r"\+?\d[\d\s\-()]{9,17}\d", text or ""):
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) in (12, 13) and digits.startswith("55"):
            return digits
        if len(digits) in (10, 11):
            return "55" + digits
    return None


def _extract_email(text: str) -> str | None:
    """First e-mail in free text, lowercased; None when absent/too long."""
    import re

    match = re.search(r"[\w\.\-]+@[\w\-]+\.[\w]{2,}", text or "")
    if not match:
        return None
    email = match.group(0).lower()
    return email if len(email) <= 254 else None


def _public_wa_text(first_text: str, locale: str = "pt", gid=None) -> str:
    """First WhatsApp hello after a web-chat visitor shares their number.

    Server-sent (not an agent tool call): send_whatsapp as a tool goes
    through HITL approval, which cannot be 'immediate'. Keep the text
    inside the anti-ban guard limits (<1000 chars, not all-caps).
    """
    import re

    excerpt = re.sub(r"https?://\S+", " ", first_text or "")
    excerpt = " ".join(excerpt.split())[:120 if gid else 140]
    if excerpt.isupper():
        excerpt = excerpt.lower()
    lang = locale if locale in ("pt", "en", "es") else "pt"
    if lang == "en":
        text = (
            "Hi there! This is Pixor's virtual assistant. "
            f'I saw your message on our site about "{excerpt}" and I\'m continuing here. '
            "Tell me more about your business — how can I help you today?"
        )
        if gid:
            text += f"\nIf you close this window, pick up where we left off: https://abos-e8i.pages.dev/?g={gid}"
    elif lang == "es":
        text = (
            "¡Hola! Soy el asistente virtual de Pixor. "
            f'Vi tu mensaje en el sitio sobre "{excerpt}" y sigo por aquí. '
            "Cuéntame más sobre tu negocio — ¿cómo puedo ayudarte hoy?"
        )
        if gid:
            text += f"\nSi cierras esta ventana, sigue por aquí: https://abos-e8i.pages.dev/?g={gid}"
    else:
        text = (
            "Oi, tudo bem? Aqui é o assistente virtual da Pixor. "
            f'Vi sua mensagem no site sobre "{excerpt}" e vim continuar por aqui. '
            "Me conta mais sobre o seu negócio — como posso ajudar você hoje?"
        )
        if gid:
            text += f"\nSe fechar esta janela, volte por aqui: https://abos-e8i.pages.dev/?g={gid}"
    return text


async def _send_public_whatsapp(org_id: str, phone: str, first_text: str, web_conv_id: str,
                                gid=None, locale: str = "pt") -> None:
    """Fire-and-forget: continue the web conversation on the visitor's
    WhatsApp the moment they share the number. Own session (the caller
    session is committed/closed by the time this runs)."""
    from sqlalchemy import select

    from aios.db.backend import db_session
    from aios.db.models import ChannelConnection, Conversation

    async with db_session() as db:
        wa_conn = (
            await db.execute(
                select(ChannelConnection).where(
                    ChannelConnection.org_id == org_id,
                    ChannelConnection.channel_type.in_(("evolution", "whatsapp")),
                    ChannelConnection.is_active == True,  # noqa: E712
                ).order_by(ChannelConnection.created_at)
            )
        ).scalars().first()
        if wa_conn is None:
            logger.warning("public_web whatsapp: no whatsapp conn for org %s", org_id)
            return
        wa_conv = (
            await db.execute(
                select(Conversation).where(
                    Conversation.org_id == org_id,
                    Conversation.channel == wa_conn.channel_type,
                    Conversation.channel_connection_id == wa_conn.id,
                    Conversation.external_id == phone,
                )
            )
        ).scalars().first()
        if wa_conv is None:
            wa_conv = Conversation(
                org_id=org_id,
                channel=wa_conn.channel_type,
                channel_connection_id=wa_conn.id,
                agent_id=wa_conn.agent_id,
                team_id=wa_conn.team_id,
                external_id=phone,
                extra_data={"source": "public_web_followup", "web_conversation_id": web_conv_id},
            )
            db.add(wa_conv)
            await db.commit()
            await db.refresh(wa_conv)
        await deliver_message(
            None,
            wa_conn.id,
            wa_conv.id,
            _public_wa_text(first_text, locale=locale, gid=gid),
            json.dumps({"from_number": phone, "msg_id": f"public-wa:{web_conv_id}"}),
        )


async def _inbound_seat_identity(db, org_id, channel_type, msg, extra, agent_or_team):
    """Seat identity only for authenticated websocket turns; never for webhooks.

    Webhook user ids are provider contacts, not org members. The websocket path
    persists user.id on this turn's Message, so verify it is still a membership.
    """
    if channel_type != "web" or (extra or {}).get("source") != "websocket":
        return None, None
    user_id = (msg.extra_data or {}).get("user_id")
    if not user_id:
        return None, None

    from sqlalchemy import select

    from aios.db.models import OrganizationMembership

    member_id = (await db.execute(
        select(OrganizationMembership.id).where(
            OrganizationMembership.org_id == org_id,
            OrganizationMembership.user_id == user_id,
        )
    )).scalar_one_or_none()
    if not member_id:
        return None, None

    agent = agent_or_team
    if hasattr(agent_or_team, "agents"):
        agents = list(agent_or_team.agents)
        agent = agents[0] if agents else None
    model = str((getattr(agent, "llm_config", None) or {}).get("model") or "") or None
    return user_id, model


def _telegram_channel_for(conn, agent_or_team, db):
    """Telegram channel built from a COPY of the connection: manager.build
    decrypts config in-place, and this session commits mid-run — building
    from the ORM row would persist the decrypted bot token in cleartext."""
    from types import SimpleNamespace

    from aios.channels.manager import manager as _cmgr

    _copy = SimpleNamespace(
        id=getattr(conn, "id", ""),
        channel_type=getattr(conn, "channel_type", ""),
        org_id=getattr(conn, "org_id", ""),
        label=getattr(conn, "label", ""),
        config=dict(getattr(conn, "config", None) or {}),
        agent_id=getattr(conn, "agent_id", None),
        team_id=getattr(conn, "team_id", None),
    )
    return _cmgr.build(_copy, agent_or_team, db)


async def _typing_refresher(tch, chat_id):
    try:
        while True:
            try:
                await tch.send_chat_action(chat_id)
            except Exception:
                pass
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        pass


async def _run_with_typing(coro, conn, agent_or_team, db, chat_id):
    """Await an agent run while refreshing the Telegram 'typing...' action."""
    task = None
    if chat_id and getattr(conn, "channel_type", "") == "telegram":
        try:
            _tch = _telegram_channel_for(conn, agent_or_team, db)
            if hasattr(_tch, "send_chat_action"):
                task = asyncio.create_task(_typing_refresher(_tch, chat_id))
        except Exception:
            task = None
    try:
        return await coro
    finally:
        if task is not None:
            task.cancel()


async def _stream_telegram_reply(auto, conv_id, text, db, conn, agent_or_team, extra):
    """Stream an autonomous run into a Telegram message edited in place.

    First meaningful chunk (>=20 chars) sends the message; later chunks
    edit it (throttled, capped). Trial boundaries reset the buffer and
    retract any already-sent draft, so a failed trial's text never
    concatenates into the retry. A chunk that would trip HITL (the
    agent quoting gated value/discount) stops the visible stream and
    retracts what was sent — gated drafts must not reach the customer
    before approval. Returns (final_text, sent_id_or_None, channel);
    sent_id None means the caller must deliver final_text normally
    (HITL/screened/buffered outcomes).
    """
    import time as _time

    from aios.core.agent import is_failed_run
    from aios.core.providers import STREAM_TOKEN
    from aios.channels.base import OutboundMessage
    from aios.channels.telegram import _plain_chat_text

    chat_id = str(extra.get("chat_id") or "")
    tch = None
    if chat_id:
        try:
            tch = _telegram_channel_for(conn, agent_or_team, db)
            if not hasattr(tch, "edit_message_text"):
                tch = None
        except Exception:
            tch = None
    if tch is None:
        return await _run_with_typing(auto.run(conv_id, text, db), conn, agent_or_team, db, chat_id), None, None

    typing_task = asyncio.create_task(_typing_refresher(tch, chat_id))
    buffer = ""
    sent_text = ""
    msg_id = None
    last_edit = 0.0
    edits = 0
    final_result = None
    gated = False

    async def _retract():
        nonlocal msg_id, sent_text, edits, last_edit
        if msg_id is not None:
            try:
                await tch.delete_message(chat_id, msg_id)
            except Exception:
                logger.debug("streaming retract failed", exc_info=True)
            msg_id = None
            sent_text = ""
            edits = 0
            last_edit = 0.0

    try:
        async for ev in auto.run_stream(conv_id, text, db):
            etype = ev.get("type")
            if etype == "trial_start":
                # New attempt: prior trial's draft (visible or not) is dead.
                await _retract()
                buffer = ""
                gated = False
                continue
            if etype == "autonomous_done":
                final_result = ev.get("result") or ""
                continue
            if etype != STREAM_TOKEN:
                continue
            buffer += ev.get("content", "")
            if gated:
                continue
            plain = _plain_chat_text(buffer)
            # Approval-gated content streams into a dead end: retract and
            # stop showing anything further this trial.
            try:
                if auto._needs_hitl(plain, text):
                    gated = True
                    await _retract()
                    continue
            except Exception:
                pass
            # Interim price/commitment sentences get the same retract-and-stop
            # treatment as HITL-gated drafts: a streamed "custa R$ 300" must
            # not sit visible while the final edit is still pending.
            try:
                from aios.core.content_scan import guard_output_text

                _plain_clean, _plain_hits = guard_output_text(plain)
                if "price_commitment" in _plain_hits:
                    gated = True
                    await _retract()
                    continue
            except Exception:
                pass
            if is_failed_run(plain):
                continue
            if msg_id is None:
                if len(plain) >= 20:
                    try:
                        msg_id = await tch.send(OutboundMessage(
                            conversation_id=conv_id,
                            text=plain,
                            channel_connection_id=getattr(conn, "id", ""),
                            extra_data={
                                "chat_id": chat_id,
                                **({"reply_to_message_id": extra["message_id"]} if extra.get("message_id") else {}),
                            },
                        ))
                        sent_text = plain
                        last_edit = _time.monotonic()
                    except Exception:
                        logger.debug("streaming first send failed; continuing buffered", exc_info=True)
            elif edits < 20:
                now = _time.monotonic()
                if now - last_edit >= 2.0 and len(plain) > len(sent_text) + 20:
                    try:
                        if await tch.edit_message_text(chat_id, msg_id, plain):
                            sent_text = plain
                            last_edit = now
                            edits += 1
                    except Exception:
                        logger.debug("streaming edit failed", exc_info=True)
    except BaseException:
        await _retract()
        raise
    finally:
        typing_task.cancel()
    final_text = final_result if final_result is not None else buffer
    # Final-state correction: interim streamed chunks already shown can't be
    # unsaid, but the settled message is edited to the guarded text below.
    final_text = await _grounded_reply(
        db, conv_id, getattr(conn, "org_id", "") or "", final_text, text
    )
    if is_failed_run(final_text) or "⏸️ [HITL]" in final_text:
        await _retract()
        return final_text, None, tch
    final_plain = _plain_chat_text(final_text)
    if msg_id is not None:
        if final_plain != sent_text:
            try:
                await tch.edit_message_text(chat_id, msg_id, final_plain)
            except Exception:
                logger.debug("streaming final edit failed", exc_info=True)
        return final_text, msg_id, tch
    # Nothing reached the customer (short/buffered run): caller delivers.
    return final_text, None, tch


async def _process_inbound_once(
    ctx,
    channel_type: str,
    channel_connection_id: str,
    conversation_id: str,
    text: str,
    user_id: str = "",
    extra_data: str = "{}",
):
    """Single attempt at processing an inbound message."""
    from aios.core.agent import AgentRuntime
    from aios.db.backend import db_session
    from aios.db.models import Agent, ChannelConnection, Conversation, Message, Team
    from aios.core.limits import check_org_limits, track_usage
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    try:
        extra = json.loads(extra_data) if isinstance(extra_data, str) else extra_data
    except json.JSONDecodeError:
        extra = {}

    async with db_session() as db:
        # find channel connection
        conn = await db.get(ChannelConnection, channel_connection_id)
        if not conn:
            logger.warning("process_inbound: channel %s not found", channel_connection_id)
            return
        # Background jobs: pass org_id for RLS-enabled mode.
        if hasattr(db, "bind_org"):
            await db.bind_org(conn.org_id)

        # Input guardrail: customer prose is untrusted. Scrubbed text is what
        # gets stored below (a stored injection replays into future contexts);
        # an injection pattern dead-letters instead of running the agent.
        from aios.core.content_scan import guard_input_text

        _raw_text = text
        text, _in_hits = guard_input_text(text, source=f"inbound:{channel_type}")
        if text is None:
            logger.warning(
                "input guardrail blocked inbound channel=%s hits=%s", channel_type, _in_hits
            )
            from aios.core.dead_letter import write_dlq

            await write_dlq(
                direction="inbound",
                channel_type=channel_type,
                job_name="aios.tasks.jobs.process_inbound",
                payload={
                    "args": [channel_type, channel_connection_id, conversation_id, _raw_text, user_id, extra_data],
                    "kwargs": {},
                },
                error="input guardrail: injection pattern",
                org_id=conn.org_id,
                channel_connection_id=channel_connection_id,
                conversation_id=conversation_id or None,
            )
            return

        # Find or create the conversation for THIS contact.
        #
        # The fallback used to be "latest conversation on this channel", which
        # put every customer of one Evolution number into a single thread: their
        # messages, the agent's replies, its memory and its RAG injections all
        # interleaved, and the inbox showed one row for the whole business.
        # A channel carries many contacts, so the thread is keyed by the
        # contact, not the channel.
        contact = extra.get("from_number") or user_id or ""
        conv = None
        if conversation_id:
            conv = await db.get(Conversation, conversation_id)
        if not conv and contact:
            conv = (await db.execute(
                select(Conversation).where(
                    Conversation.org_id == conn.org_id,
                    Conversation.channel == channel_type,
                    Conversation.channel_connection_id == channel_connection_id,
                    Conversation.external_id == contact,
                ).order_by(Conversation.created_at.desc())
            )).scalars().first()

        if not conv:
            conv = Conversation(
                org_id=conn.org_id,
                channel=channel_type,
                channel_connection_id=channel_connection_id,
                agent_id=conn.agent_id,
                team_id=conn.team_id,
                external_id=contact or None,
                extra_data=extra,
            )
            db.add(conv)
            try:
                await db.commit()
            except Exception:
                # Two workers handling the same contact's first message at once.
                # The unique index on (org, channel, connection, contact) is the
                # one that lost — take the winner's row instead of failing the
                # customer's message.
                await db.rollback()
                conv = (await db.execute(
                    select(Conversation).where(
                        Conversation.org_id == conn.org_id,
                        Conversation.channel == channel_type,
                        Conversation.channel_connection_id == channel_connection_id,
                        Conversation.external_id == contact,
                    ).order_by(Conversation.created_at.desc())
                )).scalars().first()
                if not conv:
                    raise
            await db.refresh(conv)

        # Handoff-back trigger while the conversation is in human mode: the
        # trigger ("volta pro bot") is an internal instruction, not content
        # the customer should see. Reset handover to bot and drop the
        # message row; the agent resumes on the next real message.
        from aios.core.handover import get_handover, set_handover
        from aios.core.whatsapp_guard import is_handover_return

        if is_handover_return(text or "") and get_handover(conv).get("status") == "human":
            set_handover(conv, "bot")
            try:
                await db.commit()
            except Exception:
                await db.rollback()
            return

        # save inbound message
        # Provider message id -> idempotency key. Webhook retries (Slack sends
        # event retries, Evolution redelivers) used to insert a duplicate row
        # every time because channel_message_id was never populated.
        provider_msg_id = extra.get("msg_id") or extra.get("message_id") or None
        if not provider_msg_id and channel_type == "slack" and extra.get("ts"):
            provider_msg_id = f"slack:{extra.get('channel_id', '')}:{extra.get('ts')}"
        msg = None
        if provider_msg_id:
            dup = (await db.execute(
                select(Message).where(
                    Message.org_id == conn.org_id,
                    Message.channel_message_id == provider_msg_id,
                )
            )).scalars().first()
            # Only a *completed* attempt counts as a redelivery. The inbound row
            # is committed BEFORE the agent runs, so on any transient failure the
            # retry hit this same check, logged "duplicate ignored" and returned
            # success: the customer message was never answered, nothing landed in
            # the DLQ, and the ARQ job was recorded as fine. An incomplete row now
            # falls through and resumes instead of being discarded.
            if dup and (dup.extra_data or {}).get("inbound_completed"):
                logger.info("process_inbound: duplicate %s ignored (already handled)", provider_msg_id)
                return
            if dup:
                logger.info("process_inbound: resuming incomplete attempt for %s", provider_msg_id)
                msg = dup
        if msg is None:
            msg = Message(
                conversation_id=conv.id,
                org_id=conn.org_id,
                role="user",
                content=text,
                channel_message_id=provider_msg_id,
                extra_data=extra,
            )
            db.add(msg)
        try:
            await db.commit()
        except Exception as e:
            # Lost a race with another worker on the same redelivery. The
            # unique constraint on (org_id, channel_message_id) makes the
            # second insert fail; that IS the dedup working, not an error.
            # Anything else is real and must propagate.
            if "duplicate key" in str(e).lower() or "unique" in str(type(e).__name__).lower():
                logger.info("process_inbound: duplicate %s ignored (race)", provider_msg_id)
                return
            raise

        # Public web chat backstop: a guest who drops a phone in the first
        # message must land in the CRM even if the agent never calls a CRM
        # tool. Runs before the agent (so a same-turn crm_create_deal dedups
        # against it) and fails soft — the reply is the priority.
        if (extra or {}).get("source") == "public_web":
            try:
                _section = _public_section(extra)
                if _section:
                    conv.extra_data = {
                        **(conv.extra_data or {}),
                        "current_section": _section,
                    }
                    await db.commit()
            except Exception:
                try:
                    await db.rollback()
                except Exception:
                    pass
                logger.warning(
                    "public_web section stamp failed conv=%s",
                    getattr(conv, "id", "?"), exc_info=True,
                )
            try:
                _phone = _extract_br_phone(text or "")
                _email = _extract_email(text or "")
                # Deterministic follow-up (next business day 09:00 BRT-ish
                # UTC) — computed once, reused by phone and e-mail paths.
                from datetime import datetime as _dt, timedelta as _td, timezone as _tz

                _when = _dt.now(_tz.utc).date() + _td(days=1)
                while _when.weekday() >= 5:
                    _when += _td(days=1)
                _follow_up_when = f"{_when.isoformat()}T12:00:00+00:00"
                if _phone:
                    from aios.core.crm_service import (
                        ensure_deal_for_contact as _ensure_deal,
                        update_deal as _update_deal,
                    )
                    from aios.db.models import CrmDeal

                    _existing = (await db.execute(
                        select(CrmDeal).where(CrmDeal.org_id == conn.org_id)
                    )).scalars().all()
                    _existed = any(
                        d.stage not in ("closed_won", "closed_lost")
                        and "".join(c for c in (d.lead_phone or "") if c.isdigit()) == _phone
                        for d in _existing
                    )
                    # ensure_deal_for_contact returns the deal id (str), not
                    # a (deal, created) tuple — `created` is the pre-check.
                    _deal_id = await _ensure_deal(
                        db, conn.org_id, phone=_phone, source="public_web",
                        agent_id=conn.agent_id or None,
                    )
                    if _deal_id:
                        _deal = await db.get(CrmDeal, _deal_id)
                        _ex = (_deal.extra_data or {}) if _deal else {}
                        _notes = _ex.get("notes") or _ex.get("last_ai_notes") or ""
                        _combined = (
                            ((_notes + "\n") if _notes else "")
                            + f"[webchat] {(text or '')[:300]}"
                        )[:4000]
                        await _update_deal(
                            db, conn.org_id, _deal_id,
                            notes=_combined, extra_data={"notes": _combined},
                        )
                        conv.extra_data = {
                            **(conv.extra_data or {}),
                            "deal_id": _deal_id,
                            "crm_phone": _phone,
                            "wa_scheduled": not _existed,
                        }
                        await db.commit()
                        if not _existed:
                            # First share of this number: continue the
                            # conversation on WhatsApp right away (server
                            # send — the send_whatsapp tool would HITL-block).
                            try:
                                asyncio.create_task(_send_public_whatsapp(
                                    conn.org_id, _phone, text or "", conv.id,
                                    gid=conv.external_id,
                                    locale=extra.get("locale") or "pt",
                                ))
                            except Exception:
                                logger.warning("public_web whatsapp schedule failed", exc_info=True)
                            try:
                                from aios.core.crm_service import set_follow_up as _set_fu

                                await _set_fu(
                                    db, conn.org_id, _deal_id, _follow_up_when,
                                    note="Retorno do chat do site (WhatsApp ao visitante)",
                                )
                                await db.commit()
                            except Exception:
                                logger.warning("public_web follow-up schedule failed", exc_info=True)
                            try:
                                from aios.core.owner_notify import deliver_owner

                                asyncio.create_task(deliver_owner(
                                    conn.org_id,
                                    f"Novo lead pelo chat do site (WhatsApp: {_phone})",
                                ))
                            except Exception:
                                logger.warning("public_web owner notify failed", exc_info=True)
                elif _email:
                    from aios.core.crm_service import create_deal as _create_deal_svc

                    _deal_obj, _created = await _create_deal_svc(
                        db, conn.org_id, lead_name="", lead_email=_email,
                        stage="prospection", source="public_web",
                        agent_id=conn.agent_id or None,
                        notes=f"[webchat] {(text or '')[:300]}",
                        changed_by=conn.agent_id or None,
                    )
                    conv.extra_data = {
                        **(conv.extra_data or {}),
                        "crm_email": _email,
                        "deal_id": _deal_obj.id,
                    }
                    await db.commit()
                    if _created:
                        try:
                            from aios.core.crm_service import set_follow_up as _set_fu

                            await _set_fu(
                                db, conn.org_id, _deal_obj.id, _follow_up_when,
                                note="Retorno do chat do site (e-mail ao visitante)",
                            )
                            await db.commit()
                        except Exception:
                            logger.warning("public_web follow-up schedule failed", exc_info=True)
                        try:
                            from aios.core.owner_notify import deliver_owner

                            asyncio.create_task(deliver_owner(
                                conn.org_id,
                                f"Novo lead pelo chat do site (e-mail: {_email})",
                            ))
                        except Exception:
                            logger.warning("public_web owner notify failed", exc_info=True)
                if _phone or _email:
                    try:
                        _priors = (await db.execute(
                            select(Conversation).where(
                                Conversation.org_id == conn.org_id,
                                Conversation.channel == "web",
                                Conversation.id != conv.id,
                            ).order_by(Conversation.created_at.desc()).limit(20)
                        )).scalars().all()
                        _prior = next(
                            (
                                p for p in _priors
                                if (_phone and (p.extra_data or {}).get("crm_phone") == _phone)
                                or (_email and (p.extra_data or {}).get("crm_email") == _email)
                            ),
                            None,
                        )
                        if _prior is not None:
                            _user_msgs = (await db.execute(
                                select(Message).where(
                                    Message.conversation_id == _prior.id,
                                    Message.role == "user",
                                ).order_by(Message.created_at.asc(), Message.id.asc())
                            )).scalars().all()
                            if _user_msgs:
                                _first = (_user_msgs[0].content or "")[:140]
                                _last = (_user_msgs[-1].content or "")[:140]
                                _prior_date = (
                                    _prior.created_at.date().isoformat()
                                    if _prior.created_at else "data desconhecida"
                                )
                                _summary = (
                                    f'[contexto anterior] Conversa anterior de {_prior_date} '
                                    f'neste chat. O visitante escreveu: "{_first}". '
                                    f'Último ponto: "{_last}". Continue de onde parou, '
                                    "sem repetir perguntas já respondidas."
                                )
                                try:
                                    # System-role Message row: _load_from_db
                                    # replays every role except "tool" into
                                    # agent context; public GET filters it
                                    # out so the visitor never sees the note.
                                    db.add(Message(
                                        conversation_id=conv.id,
                                        org_id=conn.org_id,
                                        role="system",
                                        content=_summary,
                                    ))
                                except Exception:
                                    logger.warning(
                                        "public_web anchor summary insert failed", exc_info=True
                                    )
                                conv.extra_data = {
                                    **(conv.extra_data or {}),
                                    "resumed_from_conv_id": _prior.id,
                                }
                                await db.commit()
                    except Exception:
                        try:
                            await db.rollback()
                        except Exception:
                            pass
                        logger.warning(
                            "public_web anchor linking failed conv=%s",
                            getattr(conv, "id", "?"), exc_info=True,
                        )
            except Exception:
                try:
                    await db.rollback()
                except Exception:
                    pass
                logger.warning(
                    "public_web crm backstop failed conv=%s",
                    getattr(conv, "id", "?"), exc_info=True,
                )

        # Human takeover (WhatsApp coexistence): the owner on the phone
        # takes over the conversation (own-number message).
        from aios.core.handover import apply_inbound_handover, get_handover
        from aios.core.whatsapp_guard import get_own_number

        _before = get_handover(conv)
        _skip_agent = apply_inbound_handover(
            conv,
            own_number=get_own_number(conn),
            contact=contact,
            text=text,
        )
        if get_handover(conv) != _before:
            try:
                await db.commit()
            except Exception:
                await db.rollback()
        if _skip_agent:
            return

        # resolve agent or team (both-bound: org's active setup decides —
        # 'multi' prefers the team, 'single'/default prefers the agent)
        agent_or_team = None
        _agent_id = conn.agent_id
        from aios.core.dispatch import org_agent_mode

        _org_multi = await org_agent_mode(db, conn.org_id) == "multi"
        if _agent_id and conn.team_id and _org_multi:
            _agent_id = None
        if _agent_id:
            agent_or_team = await db.get(Agent, conn.agent_id)
        elif conn.team_id:
            agent_or_team = await db.get(
                Team, conn.team_id, options=[selectinload(Team.agents)]
            )

        if not agent_or_team:
            logger.warning("process_inbound: no agent/team for channel %s", channel_connection_id)
            return

        # Seat gate: only authenticated websocket turns carry a persisted org
        # member id. Provider webhook ids are contacts, not seats, so they stay
        # on the legacy org-plan-only check.
        seat_user_id, seat_model = await _inbound_seat_identity(
            db, conn.org_id, channel_type, msg, extra, agent_or_team
        )
        allowed, reason = await check_org_limits(
            conn.org_id, db, user_id=seat_user_id, model=seat_model
        )
        if not allowed:
            # Deliberate refusal, not a crash: retrying cannot help. Record it
            # in the DLQ so the message is visible instead of silently dropped.
            logger.warning("process_inbound: limit hit for org %s: %s", conn.org_id, reason)
            from aios.core.dead_letter import write_dlq

            await write_dlq(
                direction="inbound",
                channel_type=channel_type,
                job_name="aios.tasks.jobs.process_inbound",
                payload={
                    "args": [channel_type, channel_connection_id, conv.id, text, user_id, extra_data],
                    "kwargs": {},
                },
                error=f"org limit: {reason}",
                org_id=conn.org_id,
                channel_connection_id=channel_connection_id,
                conversation_id=conv.id or None,
            )
            return

        # run agent with retry + team failover
        # Exceptions propagate to process_inbound wrapper for retry/DLQ.
        reply_text = None
        streamed_id = None
        if hasattr(agent_or_team, "agents"):  # Team
            from aios.core.orchestrator import TeamOrchestrator, _agent_has_model
            from aios.core.agent_health import health_tracker
            agents = list(agent_or_team.agents)
            # filter to available agents; archived members are paper roster
            # in single mode (team-only fallthrough must not wake them), but
            # multi mode is the opt-in to teams: archived roster is routable
            # there even though status stays archived (autonomous selectors
            # key on active, team routing keys on mode)
            available = [a for a in agents if health_tracker.is_available(a.id) and (_org_multi or getattr(a, "status", None) != "archived") and _agent_has_model(a)]
            if _org_multi:
                # Coordinator does it all in single; in multi the pool must
                # be specialists only, or the supervisor can still pick the
                # generalist for specialist work (marker: org_bootstrap)
                specialists = [a for a in available if (a.extra_data or {}).get("business_setup") != "business_orchestrator"]
                if specialists:
                    available = specialists
            if not available:
                # Every agent is `stopped` in the health tracker. Nothing can
                # answer; record it rather than returning quietly.
                logger.warning("process_inbound: all agents in team %s are stopped", agent_or_team.id)
                from aios.core.dead_letter import write_dlq

                await write_dlq(
                    direction="inbound",
                    channel_type=channel_type,
                    job_name="aios.tasks.jobs.process_inbound",
                    payload={
                        "args": [channel_type, channel_connection_id, conv.id, text, user_id, extra_data],
                        "kwargs": {},
                    },
                    error="every agent in the team is stopped",
                    org_id=conn.org_id,
                    channel_connection_id=channel_connection_id,
                    conversation_id=conv.id or None,
                )
                return
            orch = TeamOrchestrator(agent_or_team, available, include_archived=_org_multi)
            # db must be passed: without it AgentRuntime skips both the
            # check_org_limits gate and every Message write, so a team-bound
            # channel never recorded the agent's own replies — the next inbound
            # message reloaded history containing only the customer's turns and
            # the agent answered as if it had never spoken.
            reply_text = await _run_with_typing(orch.handle_message(conv.id, text, db), conn, agent_or_team, db, extra.get("chat_id"))
            # if team failed, try each agent individually
            if not reply_text and len(available) > 1:
                for agent in available:
                    try:
                        from aios.core.external_agent import ExternalHttpAgent, is_external_agent

                        if is_external_agent(agent):
                            reply_text = await _run_with_typing(
                                ExternalHttpAgent(agent).run(conv.id, text, db),
                                conn, agent_or_team, db, extra.get("chat_id"),
                            )
                        else:
                            runtime = AgentRuntime(agent, actor_user_id=seat_user_id or _guest_actor_id(extra, user_id))
                            _apply_public_allowlist(runtime, extra)
                            await _inject_public_section(runtime, extra, conv.id)
                            reply_text = await _run_with_typing(runtime.run(conv.id, text, db), conn, agent_or_team, db, extra.get("chat_id"))
                        if reply_text:
                            break
                    except Exception:
                        logger.exception("Team failover: agent %s failed", agent.id)
        else:  # Agent — 100% autônomo com HITL
            gov = (getattr(agent_or_team, "governance_config", None) or {})
            is_autonomous = gov.get("autonomous", True) or gov.get("autonomy") == "autonomous"
            from aios.core.external_agent import ExternalHttpAgent, is_external_agent

            if is_external_agent(agent_or_team):
                reply_text = await _run_with_typing(
                    ExternalHttpAgent(agent_or_team).run(conv.id, text, db),
                    conn, agent_or_team, db, extra.get("chat_id"),
                )
            elif is_autonomous:
                from aios.core.autonomous_agent import AutonomousAgent
                auto = AutonomousAgent(agent_or_team)
                _apply_public_allowlist(auto.runtime, extra)
                await _inject_public_section(auto.runtime, extra, conv.id)
                if seat_user_id:
                    auto.runtime.tool_engine.set_actor_context(actor_user_id=seat_user_id)
                elif _guest_actor_id(extra, user_id):
                    auto.runtime.tool_engine.set_actor_context(actor_user_id=_guest_actor_id(extra, user_id))
                # Telegram: stream tokens into a live-edited message so the
                # customer sees the answer start in ~1-2s instead of after
                # the full run. Other channels keep the buffered path.
                if channel_type == "telegram":
                    reply_text, streamed_id, _stch = await _stream_telegram_reply(
                        auto, conv.id, text, db, conn, agent_or_team, extra
                    )
                else:
                    reply_text = await _run_with_typing(auto.run(conv.id, text, db), conn, agent_or_team, db, extra.get("chat_id"))
                # Se HITL, reply_text já contém ⏸️ [HITL] — não tenta team failover
                if reply_text and "⏸️ [HITL]" in reply_text:
                    reply_text = await _grounded_reply(db, conv.id, conn.org_id, reply_text, text)
                    # Salva como pending e notifica canal mas não deliver como resposta normal
                    db.add(Message(
                        conversation_id=conv.id,
                        org_id=conn.org_id,
                        role="assistant",
                        content=reply_text,
                        **_reply_meta(agent_or_team),
                    ))
                    await db.commit()
                    # Ainda deliver para que humano veja no canal que precisa aprovar
                    await deliver_message(ctx, channel_connection_id, conv.id, reply_text, json.dumps(extra))
                    return
            else:
                from aios.core.agent import AgentRuntime
                runtime = AgentRuntime(agent_or_team, actor_user_id=seat_user_id or "")
                _apply_public_allowlist(runtime, extra)
                await _inject_public_section(runtime, extra, conv.id)
                reply_text = await _run_with_typing(runtime.run(conv.id, text, db), conn, agent_or_team, db, extra.get("chat_id"))

        if reply_text:
            # Output guardrail on the final text: AutonomousAgent/orchestrator
            # synthesis outside AgentRuntime's persist point lands here too.
            # Idempotent — already-guarded runtime replies pass unchanged
            # (corpus rebuilt only when a commitment span would strip).
            reply_text = await _grounded_reply(db, conv.id, conn.org_id, reply_text, text)
            await _ensure_reply_row(db, conv.id, conn.org_id, reply_text, agent_or_team, msg)
            await track_usage(conn.org_id, db, messages=1, tokens=len(reply_text))

            # SDR -> CRM handoff. An answered conversation used to leave no
            # trace outside the agent's context window, so whoever picked the
            # lead up next inherited a name and a phone number and nothing
            # else. Runs after the reply is already committed and fails soft:
            # a customer must never lose their answer because the CRM write
            # failed. Matching is by phone, so a deal the agent created itself
            # during the run is the row that gets enriched, not duplicated.
            try:
                if getattr(agent_or_team, "agent_type", None) is not None:
                    from aios.core.crm_handoff import ensure_deal_for_contact, record_interaction

                    # Public web: user_id is a guest uuid, not a phone — key
                    # the handoff on the number the backstop stamped (or
                    # skip the deal entirely), never on the guest id.
                    if (extra or {}).get("source") == "public_web":
                        _handoff_phone = (conv.extra_data or {}).get("crm_phone") or ""
                    else:
                        _handoff_phone = contact or user_id
                    deal_id = await ensure_deal_for_contact(
                        db,
                        org_id=conn.org_id,
                        phone=_handoff_phone,
                        name=(extra.get("from_name") or extra.get("pushName") or ""),
                        source=channel_type or "whatsapp",
                        agent_id=agent_or_team.id,
                        team_id=getattr(agent_or_team, "team_id", None),
                    )
                    if deal_id:
                        await record_interaction(
                            db,
                            deal_id,
                            conn.org_id,
                            agent_or_team.id,
                            inbound_text=text,
                            reply_text=reply_text,
                        )
                        await db.commit()
            except Exception as exc:
                # Fail-soft must also restore the session: a failed flush
                # leaves it in PendingRollback state and the reply delivery
                # below must not inherit a dead transaction.
                try:
                    await db.rollback()
                except Exception:
                    pass
                logger.warning(
                    "crm handoff failed conv=%s: %s", getattr(conv, "id", "?"), exc
                )

            # Screen failures out before they reach the customer. A run that
            # failed does not raise — AgentRuntime returns a canned apology and
            # AutonomousAgent a reflection/HITL string — so without this the
            # "⏸️ [HITL]" control token and the internal reflection text were
            # delivered verbatim as if they were the answer.
            from aios.core.agent import is_failed_run

            if is_failed_run(reply_text):
                # Log it and let a human see it in the inbox. An escalation
                # channel (Slack/email) is the next step, not a guess here.
                logger.error(
                    "process_inbound: run failed for conv %s, not delivering: %s",
                    conv.id, reply_text[:200],
                )
                # Dead-letter NOW instead of raising for wrapper retries:
                # a screened failure is deterministic (the run already
                # exhausted its own trials), so re-running it 3x only adds
                # minutes of silence before the same DLQ. Returning quietly
                # marked the ARQ job green and set inbound_completed below,
                # so a customer message that produced no answer left no
                # trace — the DLQ write below is that trace.
                from aios.core.dead_letter import write_dlq

                await write_dlq(
                    direction="inbound",
                    channel_type=channel_type,
                    job_name="aios.tasks.jobs.process_inbound",
                    payload={
                        "args": [channel_type, channel_connection_id, conversation_id, text, user_id, extra_data],
                        "kwargs": {},
                    },
                    error=f"agent run produced no answer: {str(reply_text)[:200]}",
                    org_id=conn.org_id,
                    channel_connection_id=channel_connection_id,
                    conversation_id=conv.id or None,
                )
                return
            elif streamed_id:
                # Already delivered live via streaming edits — the helper
                # applied the final text. Re-delivering would duplicate.
                logger.info("process_inbound: reply streamed to conv %s (msg %s)", conv.id, streamed_id)
            else:
                # deliver reply via channel (with retry + DLQ)
                await deliver_message(
                    ctx,
                    channel_connection_id,
                    conv.id,
                    reply_text,
                    json.dumps(extra),
                )

        # Event triggers. `fire_event_triggers` existed with zero callers, so
        # every "event" trigger the dashboard could create (documented event
        # type: message.received) was inert. Inbound is the event they describe.
        #
        # Published to the durable bus as well, not only to workflow triggers:
        # otherwise an agent subscribed to message.received (escalation,
        # sentiment watch, handoff) could never react, and "proactive agents"
        # would have nothing to observe on the highest-volume event.
        try:
            from aios.core.events import publish as publish_event

            await publish_event(
                "message.received",
                conn.org_id,
                {
                    "channel": channel_type,
                    "conversation_id": conv.id,
                    "channel_connection_id": channel_connection_id,
                    "text": text[:4000],
                    "user_id": user_id,
                    "answered": bool(reply_text),
                },
                # Conversation+message is the fact's identity, so an ARQ retry of
                # the same inbound does not re-trigger subscribers a second time.
                idempotency_key=f"msg:{channel_connection_id}:{getattr(msg, 'id', '') or conv.id}",
            )
        except Exception:
            logger.error("message.received publish failed conv=%s", getattr(conv, "id", "?"), exc_info=True)

        try:
            from aios.api.automations import fire_event_triggers

            await fire_event_triggers(
                "message.received",
                conn.org_id,
                {
                    "channel": channel_type,
                    "conversation_id": conv.id,
                    "channel_connection_id": channel_connection_id,
                    "text": text[:4000],
                    "user_id": user_id,
                    "answered": bool(reply_text),
                },
            )
        except Exception:
            logger.debug("event triggers failed for conv %s", getattr(conv, "id", "?"), exc_info=True)

        # Mark the inbound row handled. Until this flag is set a retry re-enters
        # and resumes the agent run; once set, a genuine provider redelivery is
        # skipped. Without it there was no way to tell those two cases apart.
        try:
            if msg is not None and msg.id:
                done = dict(msg.extra_data or {})
                done["inbound_completed"] = True
                msg.extra_data = done
                await db.commit()
        except Exception:
            logger.warning("process_inbound: could not mark %s completed", getattr(msg, "id", "?"))


async def _grounded_reply(
    db, conversation_id: str, org_id: str, reply_text: str, user_text: str = ""
) -> str:
    """Output-guard one final reply (see core/content_scan.py).

    On a price/commitment hit only, rebuild the grounding corpus — recent
    conversation rows (tool results persist there) plus RAG hits for the
    user's question — and re-guard: verified numbers survive, invented
    ones stay stripped. Clean replies never pay for the corpus.
    """
    from aios.core.content_scan import guard_output_text

    cleaned, hits = guard_output_text(reply_text or "")
    if "price_commitment" not in hits:
        if hits:
            logger.warning("output guardrail hits=%s", hits)
        return cleaned

    from aios.core.content_scan import grounding_corpus

    parts: list[tuple[str, str]] = []
    try:
        from sqlalchemy import select

        from aios.db.models import Message

        rows = (
            await db.execute(
                select(Message.role, Message.content)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at.desc())
                .limit(20)
            )
        ).all()
        parts.extend((str(r or ""), str(c or "")) for r, c in rows)
    except Exception:
        logger.debug("grounding corpus: recent messages unavailable", exc_info=True)
    if org_id and (user_text or "").strip():
        try:
            from aios.core.rag import search_knowledge_records

            for h in await search_knowledge_records(org_id, user_text, top_k=3):
                parts.append(("system", f"{h.get('title') or ''} {h.get('content') or ''}"))
        except Exception:
            logger.debug("grounding corpus: rag unavailable", exc_info=True)

    cleaned2, hits2 = guard_output_text(
        reply_text or "", grounded=grounding_corpus(parts)
    )
    logger.warning("output guardrail hits=%s grounded_hits=%s", hits, hits2)
    return cleaned2


async def _ensure_reply_row(
    db, conversation_id: str, org_id: str, reply_text: str, agent_or_team, user_msg=None
) -> bool:
    """Insert this turn's assistant row unless the runtime already wrote it.

    AgentRuntime.run_stream persists the final assistant message whenever it is
    given a session, and every caller wrote another one here, so each answered
    turn stored the reply twice. The guard checks only rows created at or after
    the user message, so an earlier identical reply cannot suppress this one.
    """
    from aios.db.models import Message
    from sqlalchemy import select

    if user_msg is not None and getattr(user_msg, "created_at", None) is not None:
        existing = (
            await db.execute(
                select(Message.id).where(
                    Message.conversation_id == conversation_id,
                    Message.role == "assistant",
                    Message.created_at >= user_msg.created_at,
                    Message.content == reply_text,
                )
            )
        ).first()
        if existing:
            return False
    db.add(
        Message(
            conversation_id=conversation_id,
            org_id=org_id,
            role="assistant",
            content=reply_text,
            **_reply_meta(agent_or_team),
        )
    )
    await db.commit()
    return True


async def agent_run(ctx, payload: dict):
    """Distributed agent run via ARQ — dequeues scheduler, runs AgentRuntime with retry/DLQ."""
    agent_id = payload.get("agent_id")
    conv_id = payload.get("conv_id") or payload.get("conversation_id") or ""
    text = payload.get("text") or payload.get("message") or ""
    org_id = payload.get("org_id") or ""
    attempt = payload.get("attempt", 1)
    try:
        from aios.db.models import Agent as AgentModel
        from aios.db.rls import bind_session_rls, reset_rls_org_id

        from aios.db.engine import async_session as _sess
        async with _sess() as sess:
            rls_token = await bind_session_rls(sess, org_id or None)
            try:
                agent = await sess.get(AgentModel, agent_id)
                if not agent:
                    return {"error": "agent not found"}
                gov = (agent.governance_config or {})
                is_autonomous = gov.get("autonomous", True) or gov.get("autonomy") == "autonomous"
                if is_autonomous:
                    from aios.core.autonomous_agent import AutonomousAgent
                    auto = AutonomousAgent(agent)
                    out = await auto.run(conv_id, text, sess)
                else:
                    from aios.core.agent import AgentRuntime
                    rt = AgentRuntime(agent)
                    out = await rt.run(conv_id, text)
                return {"ok": True, "output": out[:2000]}
            finally:
                if rls_token is not None:
                    reset_rls_org_id(rls_token)
    except Exception as exc:
        if attempt < 3:
            from aios.tasks.queue import get_redis_pool
            try:
                pool = await get_redis_pool()
                await pool.enqueue_job("aios.tasks.jobs.agent_run", {**payload, "attempt": attempt + 1}, _defer_by=5 * (2 ** (attempt - 1)))
            except Exception:
                pass
            else:
                # The deferred retry is queued, so return instead of raising:
                # with retry_jobs=True ARQ would retry this same attempt too,
                # and the agent would run twice for one message.
                return {"ok": False, "error": str(exc)[:500], "requeued": True}
        else:
            from aios.core.dead_letter import write_dlq
            await write_dlq(direction="outbound", channel_type="agent_run", job_name="aios.tasks.jobs.agent_run", payload=payload, error=str(exc), org_id=org_id or None, conversation_id=conv_id or None)
        raise


async def run_shared_task_job(ctx, payload: dict):
    """Run one OCP shared task in the worker, with retry + DLQ.

    The task claim itself is atomic in the DB; a retry after a claimed run must
    not re-execute the agent, so `run_shared_task` skips non-ready tasks.
    """
    task_id = str(payload.get("task_id") or "")
    org_id = str(payload.get("org_id") or "")
    attempt = int(payload.get("attempt") or 1)
    if not task_id:
        return {"error": "task_id required"}
    try:
        from aios.core.shared_task_work import run_shared_task
        from aios.db.backend import db_session

        async with db_session(org_id=org_id or None) as db:
            return await run_shared_task(db, task_id, role=payload.get("execution_role"))
    except Exception as exc:
        if attempt < 3:
            from aios.tasks.queue import get_redis_pool

            try:
                pool = await get_redis_pool()
                await pool.enqueue_job(
                    "aios.tasks.jobs.run_shared_task_job",
                    {**payload, "attempt": attempt + 1},
                    _defer_by=5 * (2 ** (attempt - 1)),
                )
            except Exception:
                pass
            else:
                return {"ok": False, "error": str(exc)[:500], "requeued": True}
        from aios.core.dead_letter import write_dlq
        await write_dlq(
            direction="outbound", channel_type="shared_task",
            job_name="aios.tasks.jobs.run_shared_task_job",
            payload=payload, error=str(exc), org_id=org_id or None,
        )
        raise


async def conversation_turn_job(ctx, payload: dict):
    """Run one API-originated conversation turn in the worker.

    The REST endpoint used to run the whole turn inside the request: the reply
    was pinned to whichever API replica took the call, a restart lost it, and
    there was no retry or DLQ. Idempotent on the user message id, so an ARQ
    retry cannot write a second turn.
    """
    from aios.core.agent import AgentRuntime
    from aios.core.limits import track_usage
    from aios.core.orchestrator import TeamOrchestrator, _agent_has_model
    from aios.db.backend import db_session
    from aios.db.models import Agent, Conversation, Message, Team
    from sqlalchemy.orm import selectinload

    message_id = payload.get("message_id", "")
    conversation_id = payload.get("conversation_id", "")
    text = payload.get("text", "")
    org_id = payload.get("org_id", "")
    user_id = str(payload.get("user_id") or "").strip()

    async with db_session(org_id=org_id or None) as db:
        msg = await db.get(Message, message_id)
        if not msg or (msg.extra_data or {}).get("turn_done"):
            return {"skipped": "already done"}
        conv = await db.get(Conversation, conversation_id)
        if not conv or conv.org_id != org_id:
            return {"skipped": "conversation gone"}

        reply_text = ""
        agent_or_team = None
        try:
            from aios.core.agent_health import health_tracker

            _conv_agent_id = conv.agent_id
            from aios.core.dispatch import org_agent_mode

            _org_multi = await org_agent_mode(db, org_id) == "multi"
            if _conv_agent_id and conv.team_id and _org_multi:
                _conv_agent_id = None
            if _conv_agent_id:
                # Direct agent wins in single mode (default), mirroring
                # _process_inbound_once (the webhook/channel path): a
                # both-bound conversation (conn.agent_id + conn.team_id are
                # both copied onto the conversation) must run the same agent
                # on every entrypoint, not TeamOrchestrator here and the
                # direct agent on webhooks. Org mode 'multi' flips both.
                agent_model = await db.get(Agent, conv.agent_id)
                if agent_model:
                    gov = agent_model.governance_config or {}
                    is_autonomous = gov.get("autonomous", True) or gov.get("autonomy") == "autonomous"
                    if is_autonomous:
                        from aios.core.autonomous_agent import AutonomousAgent

                        auto = AutonomousAgent(agent_model)
                        if user_id:
                            auto.runtime.tool_engine.set_actor_context(actor_user_id=user_id)
                        reply_text = await auto.run(conversation_id, text, db)
                    else:
                        reply_text = await AgentRuntime(
                            agent_model, actor_user_id=user_id
                        ).run(
                            conversation_id, text, db
                        )
                    agent_or_team = agent_model
            elif conv.team_id:
                team = await db.get(Team, conv.team_id, options=[selectinload(Team.agents)])
                if team and team.agents:
                    available = [a for a in team.agents if health_tracker.is_available(a.id) and (_org_multi or getattr(a, "status", None) != "archived") and _agent_has_model(a)]
                    if _org_multi:
                        specialists = [a for a in available if (a.extra_data or {}).get("business_setup") != "business_orchestrator"]
                        if specialists:
                            available = specialists
                    if available:
                        orch = TeamOrchestrator(team, available, include_archived=_org_multi)
                        reply_text = await orch.handle_message(conversation_id, text, db)
                        if reply_text:
                            agent_or_team = team
                        elif len(available) > 1:
                            # Same failover the endpoint had: one bad agent in a
                            # team must not cost the customer an answer.
                            for agent in available:
                                try:
                                    reply_text = await AgentRuntime(
                                        agent, actor_user_id=user_id
                                    ).run(
                                        conversation_id, text, db
                                    )
                                    if reply_text:
                                        agent_or_team = agent
                                        break
                                except Exception:
                                    logger.exception("Team failover: agent %s failed", agent.id)
        except Exception:
            # Leave turn_done unset so the ARQ retry runs the turn again.
            logger.exception("conversation turn failed for %s", conversation_id)
            raise

        if reply_text and agent_or_team is not None:
            reply_text = await _grounded_reply(db, conversation_id, org_id, reply_text, text)
            await _ensure_reply_row(db, conversation_id, org_id, reply_text, agent_or_team, msg)
            await track_usage(org_id, db, messages=1, tokens=len(reply_text), llm_calls=1)

        done = dict(msg.extra_data or {})
        done["turn_done"] = True
        msg.extra_data = done
        await db.commit()
        return {"ok": True}


async def mission_tick_job(ctx, payload: dict | None = None):
    """Durable mission driver. Claims each mission with a CAS lease."""
    from aios.core.business_run import advance_ready_business_runs
    from aios.core.mission_orchestrator import mission_tick
    from aios.db.engine import async_session

    payload = payload or {}
    limit = int(payload.get("limit") or 25)
    owner = str(payload.get("owner") or "") or None
    async with async_session() as db:
        out = await mission_tick(db, limit=limit, owner=owner)
        out["business_runs"] = await advance_ready_business_runs(db)
        return out


STALE_SHARED_TASK_TIMEOUT_S = 1800


async def stale_shared_task_watchdog_job(ctx, payload: dict | None = None):
    """Block SharedTasks stuck in_progress past the timeout.

    The claim is atomic, but a worker dying mid-run leaves the task
    in_progress forever. This sweep marks it blocked (coordinator can
    send it back via blocked->ready) and notifies the owner.
    """
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from aios.core.shared_task_work import _record
    from aios.db.engine import async_session as _sess
    from aios.governance.ocp import SharedTask, TransitionError, transition_task

    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        seconds=STALE_SHARED_TASK_TIMEOUT_S
    )
    blocked: list[tuple[str, str, str]] = []
    async with _sess() as sess:
        rows = (
            await sess.execute(
                select(SharedTask)
                .where(SharedTask.status == "in_progress", SharedTask.updated_at < cutoff)
                .limit(50)
            )
        ).scalars().all()
        for task in rows:
            try:
                transition_task(
                    task, "blocked", "system", "stale_watchdog",
                    f"stuck in_progress > {STALE_SHARED_TASK_TIMEOUT_S}s (worker died after claim?)",
                )
            except TransitionError:
                continue
            _record(sess, task, "task.blocked", "stale_watchdog", {"reason": "stale_watchdog"})
            blocked.append((str(task.org_id), str(task.title or ""), str(task.id)))
        await sess.commit()
    for org_id, title, task_id in blocked:
        try:
            from aios.core.owner_notify import deliver_owner

            await deliver_owner(
                org_id,
                f"[OCP task {task_id}] '{title}' travada em execução por mais de "
                f"{STALE_SHARED_TASK_TIMEOUT_S}s — marcada blocked. Reenvie quando quiser retomar.",
                urgency="blocker",
                requires_ack=True,
            )
        except Exception:
            logger.exception("stale watchdog: owner notification failed for task %s", task_id)
    return {"blocked_stale": len(blocked)}


async def workflow_run_job(ctx, payload: dict):
    wf_id = payload.get("workflow_id")
    run_id = payload.get("run_id")
    try:
        from aios.db.models import Workflow, WorkflowRun

        from aios.core.workflow import (
            WorkflowDef,
            WorkflowEngine,
            WorkflowLeaseError,
            WorkflowNode as WNode,
        )
        from sqlalchemy.orm import selectinload
        from aios.db.engine import async_session as _sess
        from aios.db.rls import bind_session_rls, reset_rls_org_id
        async with _sess() as sess:
            rls_token = await bind_session_rls(sess, None)
            try:
                wf = await sess.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
                run = await sess.get(WorkflowRun, run_id)
                if not wf or not run:
                    return
                if run.status == "done":
                    return {"skipped": "already done"}
                org_id = getattr(run, "org_id", None) or getattr(wf, "org_id", None)
                if rls_token is not None:
                    reset_rls_org_id(rls_token)
                    rls_token = await bind_session_rls(sess, org_id)
                wdef = WorkflowDef(id=wf.id, name=wf.name, timeout=wf.timeout_seconds, entry_node=wf.entry_node_id)
                for n in wf.nodes:
                    wdef.nodes[n.id] = WNode(id=n.id, agent_id=n.agent_id, tool_name=n.tool_name, tool_args=n.tool_args or {}, depends_on=n.depends_on or [], condition=n.condition, output_key=n.output_key, timeout=n.timeout_seconds, on_failure=n.on_failure or "fail", retry_count=n.retry_count or 0)
                eng = WorkflowEngine()
                try:
                    res = await eng.run(
                        wdef,
                        run.conversation_id or run.id,
                        (run.inputs or {}).get("input", ""),
                        resume_outputs=dict(run.outputs or {}),
                        resume_status=dict(run.node_status or {}),
                        require_lease=True,
                    )
                except WorkflowLeaseError:
                    # Another worker owns this run; its result is authoritative.
                    return {"skipped": "lease_held", "run_id": run_id}
                run.status = "done" if res.ok() else "failed"
                # Quiet node outputs become "" so downstream nodes and run
                # history never echo the no-op token as a report.
                from aios.core.routine_quiet import strip_quiet_outputs

                run.outputs = strip_quiet_outputs(res.outputs or {})
                run.node_status = res.node_status
                if res.errors:
                    run.error = str(res.errors)
                await sess.commit()
            finally:
                if rls_token is not None:
                    reset_rls_org_id(rls_token)
    except Exception as exc:
        from aios.core.dead_letter import write_dlq
        await write_dlq(direction="outbound", channel_type="workflow", job_name="aios.tasks.jobs.workflow_run_job", payload=payload, error=str(exc))
        raise


async def quota_alert_job(ctx, payload: dict):
    from aios.core.limits import _send_quota_alert

    await _send_quota_alert(str(payload.get("org_id") or ""), payload.get("pct", 0), payload.get("plan", ""))


def render_event_instruction(ev) -> str:
    """Turn an event into the instruction an autonomous agent receives.

    A named function so the wording is testable and stable — subscribed agents
    start depending on this text, and a silent rewording would change the
    behaviour of every one of them.
    """
    payload = json.dumps(ev.payload, ensure_ascii=False, default=str)[:4000]
    text = (
        f"[event] {ev.event_type}\n"
        f"occurred_at: {ev.ts}\n"
        f"event_id: {ev.event_id}\n"
        f"data: {payload}\n\n"
        "You are subscribed to this event type. Decide and act autonomously: "
        "if it needs action, use your tools and do it now; if it needs no "
        "action, do nothing. Do not ask for confirmation unless a tool "
        "requires approval. "
        "Leave durable progress in your reply — what you did and the next "
        "action — so the run leaves a trace even if interrupted. A plan "
        "announced without action does not count as done. "
        "If nothing needs action or reporting, reply with exactly "
        "[[no-update]] and nothing else — a quiet run ends silently."
    )
    if ev.event_type == "crm.deal_stalled":
        # Proactive follow-up (OpenBot pattern): prepare the move, but the
        # human gate stays — a draft/nudge proposal goes through approval,
        # never a message straight to the lead.
        text += (
            "\nThis is a stalled/follow-up-due deal. Prepare the next step "
            "(draft message or proposal) and route it through the normal "
            "approval/human gate. Never send anything to the lead without "
            "approval."
        )
    return text


async def event_consume_job(ctx, payload: dict | None = None):
    """Drain the durable event stream and dispatch to subscribed agents.

    Registered as an ARQ cron job: the timer is only a wake-up nudge, the work
    is still event-driven — no event, no agent activity. A job rather than a
    long-lived loop so a crash is a retry instead of a dead consumer, and so a
    second web replica cannot spawn a competing reader.
    """
    from aios.core.events import consume_once

    return {"handled": await consume_once(block_ms=1000, count=20)}


async def proactive_event_job(ctx, payload: dict):
    """Run one agent because it subscribed to the dispatched event.

    Unlike ``agent_run`` there is no inbound message to answer, so the event
    becomes an instruction and the agent chooses what to do with it.
    """
    from aios.core.events import EventEnvelope, agent_matches_event, publish
    from aios.core.routine_enforcement import (
        RoutineSideEffectBlocked,
        enforce_routine_side_effect,
        routine_idempotency_key,
    )
    from aios.db.engine import async_session as _sess
    from aios.db.models import Agent as AgentModel
    from aios.db.rls import bind_session_rls, reset_rls_org_id

    event = payload.get("event") or {}
    agent_id = payload.get("agent_id", "")
    org_id = payload.get("org_id", "")
    routine_meta = payload.get("routine") if isinstance(payload.get("routine"), dict) else {}
    ev = EventEnvelope.from_dict(event)
    # Defense-in-depth for the dispatch actor filter: never run an agent
    # on its own CRM stage-change event (stale/redelivered payloads).
    if ev.event_type.startswith("crm.stage_changed.") and ev.actor_id and ev.actor_id == agent_id:
        return {"skipped": "actor", "agent_id": agent_id}

    try:
        async with _sess() as sess:
            rls_token = await bind_session_rls(sess, org_id or None)
            try:
                agent = await sess.get(AgentModel, agent_id)
                # org check is the tenant boundary: a dispatched agent that is not
                # in the event's org is a routing bug, not a transient failure.
                if not agent or agent.org_id != org_id:
                    logger.error("proactive_event_job: agent %s not in org %s", agent_id, org_id)
                    return {"error": "agent not found in org"}

                # Re-check the subscription: it may have been removed between
                # publish and dispatch, and a stale run must not execute.
                # Default event bindings (AGENT_EVENTS inverse) also count.
                # Direct wakes (wakeup_agent, liveness continuation, approval
                # decision) name this exact agent — subscription re-check
                # would skip them for agents without a matching binding.
                if not payload.get("_direct_wake") and not agent_matches_event(agent, ev.event_type):
                    logger.info(
                        "proactive_event_job: %s no longer matches %s", agent_id, ev.event_type
                    )
                    return {"skipped": "unsubscribed"}

                routine_id = str(
                    routine_meta.get("routine_id")
                    or f"event_subscription:{agent_id}:{ev.event_type}"
                )
                action = "proactive_event_dispatch"
                idem = str(
                    routine_meta.get("idempotency_key")
                    or routine_idempotency_key(routine_id, action, ev.idempotency_key or ev.event_id)
                )
                # Only an explicitly configured routine policy may add a
                # routine-level gate. The agent runtime already HITL-gates tools;
                # inventing a deny-all policy here would block every event with no
                # approval to find.
                if routine_meta:
                    side_effects = routine_meta.get("side_effects") or []
                    approval_required = bool(routine_meta.get("approval_required", True))
                    approved = bool(routine_meta.get("approved", False))
                    approval_fingerprint = routine_meta.get("approval_fingerprint")
                    effects = list(side_effects) if isinstance(side_effects, list) else [str(side_effects)]
                    routine = type(
                        "Routine",
                        (),
                        {
                            "routine_id": routine_id,
                            "org_id": org_id,
                            "source_type": str(routine_meta.get("source_type") or "event_subscription"),
                            "mode": str(routine_meta.get("mode") or "reactive"),
                        },
                    )()
                    try:
                        await enforce_routine_side_effect(
                            db=sess,
                            routine=routine,
                            action=action,
                            side_effects=effects,
                            approval_required=approval_required,
                            idempotency_key=idem,
                            approved=approved,
                            approval_fingerprint=str(approval_fingerprint) if approval_fingerprint else None,
                        )
                    except RoutineSideEffectBlocked as exc:
                        logger.warning("proactive_event_job blocked: %s", exc)
                        approval = None
                        try:
                            from aios.core.routine_enforcement import request_routine_side_effect_approval

                            dispatch_payload = {
                                "agent_id": agent_id,
                                "org_id": org_id,
                                "event": event,
                                "routine": {
                                    **routine_meta,
                                    "routine_id": routine_id,
                                    "idempotency_key": idem,
                                    "approval_fingerprint": str(approval_fingerprint) if approval_fingerprint else None,
                                    "side_effects": effects,
                                    "approval_required": approval_required,
                                    "source_type": str(routine_meta.get("source_type") or "event_subscription"),
                                    "mode": str(routine_meta.get("mode") or "reactive"),
                                },
                            }
                            approval = await request_routine_side_effect_approval(
                                sess,
                                org_id=org_id,
                                routine_id=routine_id,
                                action=action,
                                idempotency_key=idem,
                                side_effects=effects,
                                mode=str(routine_meta.get("mode") or "reactive"),
                                source_type=str(routine_meta.get("source_type") or "event_subscription"),
                                context_summary=f"Proactive event {ev.event_type} agent={agent_id}",
                                requested_by=None,
                                approval_fingerprint=str(approval_fingerprint) if approval_fingerprint else None,
                                dispatch_job="proactive_event_job",
                                dispatch_payload=dispatch_payload,
                            )
                        except Exception:
                            logger.debug("proactive_event_job: approval request failed", exc_info=True)
                        return {
                            "blocked": True,
                            "routine_id": routine_id,
                            "action": action,
                            "idempotency_key": idem,
                            "reason": str(exc),
                            "approval_requested": bool(approval),
                            "approval": approval,
                        }

                instruction = render_event_instruction(ev)
                liveness_meta = payload.get("_liveness") if isinstance(payload.get("_liveness"), dict) else {}
                liveness_attempt = int(liveness_meta.get("attempt") or 0)
                if liveness_attempt:
                    instruction += (
                        f"\n\n[liveness continuation {liveness_attempt}: the previous run "
                        f"ended as {liveness_meta.get('reason') or 'plan_only'} without acting. "
                        "Execute the work now with your tools; do not reply with a plan only.]"
                    )
                gov = agent.governance_config or {}
                is_autonomous = gov.get("autonomous", True) or gov.get("autonomy") == "autonomous"

                # Same execution path as inbound runs, so governance, model routing,
                # memory and tool guards behave identically for proactive work.
                from aios.core.external_agent import ExternalHttpAgent, is_external_agent

                if is_external_agent(agent):
                    runner_ext = ExternalHttpAgent(agent)
                    out = await runner_ext.run("", instruction, sess)
                    provenance = None
                    run_tool_calls = 0
                elif is_autonomous:
                    from aios.core.autonomous_agent import AutonomousAgent

                    runner = AutonomousAgent(agent)
                    out = await runner.run("", instruction, sess)
                    provenance = getattr(runner.runtime, "stage_provenance", None)
                    run_tool_calls = getattr(runner.runtime, "last_tool_calls", 0)
                else:
                    from aios.core.agent import AgentRuntime

                    # No db arg: AgentRuntime takes a DatabaseBackend, not the
                    # AsyncSession this job holds. Same call shape as agent_run.
                    runtime = AgentRuntime(agent)
                    out = await runtime.run("", instruction)
                    provenance = getattr(runtime, "stage_provenance", None)
                    run_tool_calls = getattr(runtime, "last_tool_calls", 0)

                # Same screening as the inbound path: a failure notice or HITL
                # reflection is not a result. Publishing it would mark the event
                # done and wake downstream automations on a run that did nothing.
                from aios.core.agent import is_failed_run

                if is_failed_run(out):
                    logger.error(
                        "proactive_event_job: run failed for agent=%s event=%s, not publishing completion: %s",
                        agent_id, ev.event_type, str(out)[:200],
                    )
                    return {"ok": False, "agent_id": agent_id, "output": str(out)[:2000]}

                # Quiet run: nothing to report. End silently — publishing a
                # completion would wake downstream automations (and any
                # digest listeners) for a no-op.
                from aios.core.routine_quiet import is_quiet_result

                if is_quiet_result(out):
                    return {"ok": True, "quiet": True, "agent_id": agent_id}

                # Liveness: a plan-only/empty run did not act. Re-wake the
                # same agent on the same event a bounded number of times;
                # on exhaustion surface needs-attention instead of letting
                # the event die silently as a "completed" no-op.
                from aios.core.run_liveness import (
                    MAX_LIVENESS_CONTINUATIONS,
                    classify_run_liveness,
                )

                liveness = classify_run_liveness(out, run_tool_calls)
                if liveness in ("plan_only", "empty_response"):
                    if liveness_attempt < MAX_LIVENESS_CONTINUATIONS:
                        from aios.tasks.queue import enqueue_job

                        cont_payload = {
                            **payload,
                            "_direct_wake": True,
                            "_liveness": {
                                "attempt": liveness_attempt + 1,
                                "reason": liveness,
                                "source_event_id": ev.event_id,
                            },
                        }
                        # Original dispatch already passed routine gating;
                        # re-gating the continuation on the same idempotency
                        # key would dead-end it as a duplicate side effect.
                        cont_payload.pop("routine", None)
                        await enqueue_job(
                            "aios.tasks.jobs.proactive_event_job", cont_payload
                        )
                        return {
                            "ok": True,
                            "liveness_continuation": True,
                            "liveness_attempt": liveness_attempt + 1,
                            "agent_id": agent_id,
                        }
                    await publish(
                        "agent.needs_attention",
                        org_id,
                        {
                            "agent_id": agent_id,
                            "agent_name": agent.name,
                            "source_event": ev.event_type,
                            "source_event_id": ev.event_id,
                            "liveness": liveness,
                            "continuations_exhausted": MAX_LIVENESS_CONTINUATIONS,
                            "output": str(out)[:1000],
                        },
                        actor_id=agent_id,
                        idempotency_key=f"{ev.idempotency_key}:{agent_id}:liveness:{liveness}",
                    )
                    return {
                        "ok": False,
                        "liveness_exhausted": liveness,
                        "agent_id": agent_id,
                    }

                # Emit what the agent did so downstream automations can react too.
                await publish(
                    "agent.proactive_completed",
                    org_id,
                    {
                        "agent_id": agent_id,
                        "agent_name": agent.name,
                        "source_event": ev.event_type,
                        "source_event_id": ev.event_id,
                        "output": str(out)[:4000],
                        "icm_provenance": provenance,
                    },
                    actor_id=agent_id,
                    idempotency_key=f"{ev.idempotency_key}:{agent_id}:done",
                )
                return {"ok": True, "agent_id": agent_id, "output": str(out)[:2000]}
            finally:
                if rls_token is not None:
                    reset_rls_org_id(rls_token)
    except Exception as exc:
        logger.exception("proactive_event_job failed agent=%s event=%s", agent_id, ev.event_type)
        from aios.core.dead_letter import write_dlq

        await write_dlq(
            direction="outbound",
            channel_type="proactive_event",
            job_name="aios.tasks.jobs.proactive_event_job",
            payload=payload,
            error=str(exc),
            org_id=org_id or None,
        )
        raise


async def workday_job(ctx, payload: dict | None = None):
    """Clock every proactive agent in and hand it its board for the day.

    This is the piece that makes an agent behave like an employee rather than a
    reaction function. `proactive_event_job` only ever ran an agent when
    something had been published, so an agent with no subscriptions to anything
    did nothing, ever. A Closer with fifty open deals had no way to learn that.

    It runs from the work the agent already owns rather than from a new table:
    its open deals, ranked by the timing score, with due follow-ups first. So
    the board reflects yesterday simply because yesterday was recorded.

    One agent failing must not cost the others their morning, so each run is
    isolated and failures are logged rather than raised: a raise here would
    abandon every agent after the first. They are not dead-lettered, deliberately
    — a DLQ entry implies the work should be retried, and tomorrow's board is
    derived from the same CRM state, so the retry happens naturally. What the
    owner needs instead is to hear about it, which is what the digest below is
    for.
    """
    from sqlalchemy import select

    from aios.core.workday import (
        board_for_agent,
        org_workday_enabled,
        render_board,
        should_work_day,
    )
    from aios.db.backend import db_session
    from aios.db.models import Agent, Organization

    payload = payload or {}
    target_agent_id = str(payload.get("agent_id") or "").strip()
    target_org_id = str(payload.get("org_id") or "").strip()

    worked, empty, failed, paused = 0, 0, 0, 0
    # Per-org, because each org has its own owner to tell. A single global
    # digest would report another tenant's numbers to whoever reads it.
    by_org: dict[str, dict] = {}

    async with db_session() as db:
        if target_agent_id:
            # Background jobs: pass org_id for RLS-enabled mode when known.
            if target_org_id and hasattr(db, "bind_org"):
                await db.bind_org(target_org_id)
            agent = await db.get(Agent, target_agent_id)
            if not agent or (target_org_id and agent.org_id != target_org_id):
                logger.warning("workday_job: target agent missing/cross-org agent=%s org=%s", target_agent_id, target_org_id)
                return {"worked": 0, "empty": 0, "failed": 1, "orgs_paused": 0, "reason": "agent_not_found"}
            org = await db.get(Organization, agent.org_id)
            if not org or not org_workday_enabled(org):
                return {"worked": 0, "empty": 0, "failed": 0, "orgs_paused": 1}
            agents = [agent] if agent.status == "active" else []
        else:
            orgs = (
                await db.execute(
                    select(Organization).where(Organization.is_active == True)  # noqa: E712
                )
            ).scalars().all()
            # The org switch is checked here and nowhere subtler, so "off" is
            # unambiguous: no org means no run, and the per-agent flag cannot
            # re-enable a paused org on its own.
            live = [o for o in orgs if org_workday_enabled(o)]
            paused = len(orgs) - len(live)
            agents = []
            for o in live:
                # Background jobs: pass org_id for RLS-enabled mode.
                async with db_session(org_id=o.id) as org_db:
                    org_agents = (
                        await org_db.execute(
                            select(Agent).where(Agent.org_id == o.id, Agent.status == "active")
                        )
                    ).scalars().all()
                    agents.extend(org_agents)

    for agent in agents:
        if not should_work_day(agent):
            continue
        try:
            # Background jobs: pass org_id for RLS-enabled mode.
            async with db_session(org_id=agent.org_id) as db:
                fresh = await db.get(Agent, agent.id)
                if not fresh or not should_work_day(fresh):
                    continue
                board = await board_for_agent(fresh, db)
                instruction = render_board(board)
                if not instruction:
                    empty += 1
                    continue

                from aios.core.routine_enforcement import (
                    RoutineSideEffectBlocked,
                    enforce_routine_side_effect,
                    routine_idempotency_key,
                )

                routine_id = f"workday:{fresh.id}"
                action = "workday_board_dispatch"
                idem = routine_idempotency_key(routine_id, action, board["date"])
                routine = type(
                    "Routine",
                    (),
                    {
                        "routine_id": routine_id,
                        "org_id": fresh.org_id,
                        "source_type": "workday",
                        "mode": "proactive",
                    },
                )()
                routine_policy = (fresh.extra_data or {}).get("workday_routine") or {}
                # No configured policy means no routine-level gate; tool-level
                # HITL remains authoritative for actual side effects.
                if isinstance(routine_policy, dict) and routine_policy:
                    side_effects = routine_policy.get("side_effects") or []
                    effects = list(side_effects) if isinstance(side_effects, list) else [str(side_effects)]
                    try:
                        await enforce_routine_side_effect(
                            db=db,
                            routine=routine,
                            action=action,
                            side_effects=effects,
                            approval_required=bool(routine_policy.get("approval_required", True)),
                            idempotency_key=idem,
                            approved=bool(routine_policy.get("approved", False)),
                            approval_fingerprint=(
                                str(routine_policy.get("approval_fingerprint"))
                                if routine_policy.get("approval_fingerprint")
                                else None
                            ),
                        )
                    except RoutineSideEffectBlocked as exc:
                        logger.warning("workday blocked for agent %s: %s", fresh.id, exc)
                        try:
                            from aios.core.routine_enforcement import request_routine_side_effect_approval

                            dispatch_payload = {
                                "agent_id": fresh.id,
                                "org_id": fresh.org_id,
                                "date": board["date"],
                                "routine": {
                                    **(routine_policy if isinstance(routine_policy, dict) else {}),
                                    "routine_id": routine_id,
                                    "idempotency_key": idem,
                                    "side_effects": effects,
                                    "approval_required": bool(routine_policy.get("approval_required", True)),
                                    "approval_fingerprint": (
                                        str(routine_policy.get("approval_fingerprint"))
                                        if routine_policy.get("approval_fingerprint")
                                        else None
                                    ),
                                    "source_type": "workday",
                                    "mode": "proactive",
                                },
                            }
                            await request_routine_side_effect_approval(
                                db,
                                org_id=fresh.org_id,
                                routine_id=routine_id,
                                action=action,
                                idempotency_key=idem,
                                side_effects=effects,
                                mode="proactive",
                                source_type="workday",
                                context_summary=f"Workday dispatch agent={fresh.id} date={board['date']}",
                                requested_by=None,
                                approval_fingerprint=(
                                    str(routine_policy.get("approval_fingerprint"))
                                    if routine_policy.get("approval_fingerprint")
                                    else None
                                ),
                                dispatch_job="workday_job",
                                dispatch_payload=dispatch_payload,
                            )
                        except Exception:
                            logger.debug("workday: approval request failed", exc_info=True)
                        failed += 1
                        _stats = by_org.setdefault(fresh.org_id, {"worked": 0, "failed": 0, "failures": []})
                        _stats["failed"] += 1
                        _stats["failures"].append((fresh.name or fresh.id, str(exc)))
                        continue

                gov = fresh.governance_config or {}
                is_autonomous = gov.get("autonomous", True) or gov.get("autonomy") == "autonomous"
                if is_autonomous:
                    from aios.core.autonomous_agent import AutonomousAgent

                    out = await AutonomousAgent(fresh).run("", instruction, db)
                else:
                    from aios.core.agent import AgentRuntime

                    out = await AgentRuntime(fresh).run("", instruction)
                worked += 1
                _stats = by_org.setdefault(fresh.org_id, {"worked": 0, "failed": 0, "failures": []})
                _stats["worked"] += 1

                from aios.core.events import publish as publish_event

                await publish_event(
                    "agent.workday_completed",
                    fresh.org_id,
                    {
                        "agent_id": fresh.id,
                        "agent_name": fresh.name,
                        "items": board["count"],
                        "overdue": board["overdue"],
                        "output": str(out)[:4000],
                    },
                    actor_id=fresh.id,
                    # One board per agent per day. Without this a retried or
                    # duplicated run would have the agent work the same deals
                    # twice, which is worse than not working them.
                    idempotency_key=f"workday:{fresh.id}:{board['date']}",
                )
        except Exception as exc:
            failed += 1
            _stats = by_org.setdefault(agent.org_id, {"worked": 0, "failed": 0, "failures": []})
            _stats["failed"] += 1
            _stats["failures"].append((agent.name or agent.id, str(exc)))
            logger.exception("workday failed for agent %s: %s", agent.id, exc)

    # The owner asked to be kept aware, and a workday that runs silently is the
    # one thing worse than no workday: agents act and nobody hears about it.
    # Failures lead the message, because "3 agents failed" buried under deal
    # counts is the part that actually matters.
    try:
        await _notify_owner_digest(by_org)
    except Exception:
        logger.exception("workday digest failed")

    logger.info(
        "workday: %d worked, %d empty board, %d failed, %d org(s) opted out",
        worked, empty, failed, paused,
    )
    return {"worked": worked, "empty": empty, "failed": failed, "orgs_paused": paused}


async def _notify_owner_digest(by_org: dict):
    """One Slack message per org: who worked their board, and what broke.

    Failures lead the message. "3 agents failed" buried under deal counts is the
    part that actually matters, and a digest that only reports the good news is
    how a channel stops being read.
    """
    from aios.core.meetings import human_slack_targets, post_to_slack

    for org_id, stats in (by_org or {}).items():
        worked = stats.get("worked", 0)
        failed = stats.get("failed", 0)
        failures = stats.get("failures", [])
        if worked == 0 and failed == 0:
            # Nothing happened. A daily "nothing happened" is how people learn
            # to ignore the channel.
            continue

        targets = await human_slack_targets(org_id, team_id="")
        if not targets:
            logger.info("workday digest skipped for org %s: no owner Slack DM", org_id)
            continue

        plural = "s" if worked != 1 else ""
        body = f"*Jornada diária* — {worked} agente{plural} trabalharam a fila"
        if failed:
            body += f"\n:rotating_light: *{failed} falharam* e precisam de olhada"
        if failures:
            rows = "\n".join(f"• `{name}`: {err[:140]}" for name, err in failures[:10])
            body += f"\n\n*Falhas:*\n{rows}"
        if stats.get("paused"):
            body += "\n\n_Organizações com a jornada pausada: este turno foi menor._"

        import asyncio

        try:
            for t in targets:
                try:
                    await asyncio.to_thread(
                        post_to_slack, t["token"], t["channel"], body
                    )
                except Exception:
                    logger.warning(
                        "workday digest post failed org=%s channel=%s",
                        org_id, t.get("channel"), exc_info=True,
                    )
        except Exception:
            logger.warning("workday digest loop failed org=%s", org_id, exc_info=True)


async def budget_alert_job(ctx, payload: dict):
    """Delivered by limits.py when a budget crosses 80/90/100%.

    This job did not exist: enqueue_job to a missing ARQ function fails at
    runtime, so no budget alert ever fired. Registered in FUNCTIONS below.
    """
    from aios.core.limits import _send_budget_alert

    await _send_budget_alert(
        str(payload.get("org_id") or ""),
        payload.get("budget_id", ""),
        payload.get("pct", 0),
        payload.get("spent_brl", 0.0),
    )


async def transcribe_voice_recording(ctx, recording_id: str, language: str = "pt"):
    """Transcribe a voice recording using Whisper."""
    from aios.db.backend import db_session
    from aios.db.models import VoiceRecording
    from aios.core.storage import backend

    logger.info("Starting transcription for recording %s", recording_id)

    
    try:
        async with db_session() as db:
            recording = await db.get(VoiceRecording, recording_id)
            if not recording:
                logger.error("Recording %s not found", recording_id)
                return {"error": "Recording not found"}
            # Background jobs: pass org_id for RLS-enabled mode.
            if hasattr(db, "bind_org"):
                await db.bind_org(recording.org_id)
            
            if not recording.recording_storage_path:
                recording.transcript_status = "failed"
                await db.commit()
                return {"error": "No audio file"}
            
            # Read audio file
            audio_content = await backend().read(recording.recording_storage_path)
            if not audio_content:
                recording.transcript_status = "failed"
                await db.commit()
                return {"error": "Audio file not found in storage"}
            
            # Call Whisper API
            import httpx
            # ctx["settings"] is a plain dict, so getattr() always returned the
            # default and any configured voice_stt_url was silently ignored --
            # transcription always went to http://voice-stt:9000 even when the
            # operator pointed it somewhere else.
            from aios.config import settings as _cfg
            _s = ctx.get("settings") or {}
            _stt = _s.get("voice_stt_url") if isinstance(_s, dict) else getattr(_s, "voice_stt_url", None)
            whisper_url = _stt or _cfg.voice_stt_url or ""
            if not whisper_url:
                # No STT configured. Defaulting to a host that only exists under
                # an opt-in compose profile turned every transcription into a DNS
                # failure; say so plainly instead.
                recording.transcript_status = "failed"
                await db.commit()
                return {"error": "no STT configured (AIOS_VOICE_STT_URL)"}

            async with httpx.AsyncClient(timeout=300) as client:
                files = {"file": (f"recording-{recording.call_sid}.mp3", audio_content, "audio/mpeg")}
                data = {"language": language, "response_format": "text"}
                resp = await client.post(f"{whisper_url.rstrip('/')}/asr", files=files, data=data)

                if resp.status_code == 200:
                    # whisper-asr-webservice answers {"text": ...} as JSON even
                    # when response_format=text, so storing resp.text verbatim
                    # put a JSON blob in the transcript field.
                    raw = resp.text.strip()
                    transcript = raw
                    if raw.startswith("{"):
                        try:
                            transcript = json.loads(raw).get("text", raw)
                        except json.JSONDecodeError:
                            transcript = raw
                    recording.transcript = transcript
                    recording.transcript_status = "completed"
                    recording.transcript_language = language
                    await db.commit()
                    logger.info("Transcription completed for recording %s", recording_id)
                    return {"ok": True, "transcript": transcript}
                else:
                    recording.transcript_status = "failed"
                    await db.commit()
                    logger.error("Whisper transcription failed: %s", resp.text)
                    return {"error": f"Whisper error: {resp.text}"}
                    
    except Exception as e:
        logger.exception("Transcription failed for recording %s", recording_id)
        try:
            async with db_session() as db:
                recording = await db.get(VoiceRecording, recording_id)
                if recording:
                    if hasattr(db, "bind_org"):
                        await db.bind_org(recording.org_id)
                    recording.transcript_status = "failed"
                    await db.commit()
        except Exception:
            pass
        return {"error": str(e)}


async def download_voice_recording(ctx, recording_id: str, recording_url: str):
    """Download a voice recording from URL and store in S3/local storage."""
    from aios.db.backend import db_session
    from aios.db.models import VoiceRecording
    from aios.core.storage import save_artifact
    import httpx
    
    # Log the host only: provider recording URLs carry auth query params.
    from urllib.parse import urlparse as _urlparse

    try:
        _host = _urlparse(recording_url or "").hostname or "?"
    except Exception:
        _host = "?"
    logger.info("Downloading voice recording %s from %s", recording_id, _host)

    # recording_url arrives in the voice webhook body. The webhook is secret-
    # gated, but the URL itself is caller-controlled — fetch it through the
    # same SSRF guard as every other agent-fetched URL.
    from aios.tools.ssrf import check_url

    blocked = check_url(recording_url or "")
    if blocked:
        logger.warning("Recording download blocked (SSRF): %s", blocked)
        return {"error": f"URL bloqueada: {blocked}"}

    try:
        async with db_session() as db:
            recording = await db.get(VoiceRecording, recording_id)
            if not recording:
                logger.error("Recording %s not found", recording_id)
                return {"error": "Recording not found"}
            # Background jobs: pass org_id for RLS-enabled mode.
            if hasattr(db, "bind_org"):
                await db.bind_org(recording.org_id)
            
            # Download audio file
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.get(recording_url)
                if resp.status_code != 200:
                    logger.error("Failed to download recording: %s", resp.status_code)
                    return {"error": f"Download failed: {resp.status_code}"}
                
                audio_content = resp.content
            
            # Save to storage
            filename = f"recording-{recording.call_sid}.mp3"
            result = await save_artifact(
                db=db,
                org_id=recording.org_id,
                filename=filename,
                content=audio_content,
                content_type="audio/mpeg",
                conversation_id=recording.conversation_id,
                description=f"Voice recording for call {recording.call_sid}",
            )
            
            recording.recording_storage_path = result["id"]
            recording.duration_seconds = len(audio_content) // 32000  # rough estimate for mp3
            await db.commit()
            
            logger.info("Downloaded and saved recording %s", recording_id)
            
            # Queue transcription
            from aios.tasks.queue import enqueue_job
            await enqueue_job("transcribe_voice_recording", recording_id=recording_id, language="pt")
            
            return {"ok": True, "storage_path": result["id"]}
            
    except Exception as e:
        logger.exception("Download failed for recording %s", recording_id)
        return {"error": str(e)}


def _commitment_audit(action: str, org_id: str, details: dict) -> None:
    try:
        from aios.core.audit_sink import append as _audit_append

        _audit_append(org_id or "system", action, {"component": "jobs.process_commitment_at_risk", **details})
    except Exception:
        logger.debug("commitment audit failed action=%s", action, exc_info=True)


async def _enqueue_commitment_outbox(event_type: str, payload: dict, *, business_trace_id: str, idempotency_key: str, org_id: str):
    if event_type != "agent.action.completed":
        _commitment_audit("commitment.outbox.rejected", org_id, {"event_type": event_type, "reason": "unexpected_event"})
        raise ValueError(f"unexpected commitment outbox event: {event_type}")
    _commitment_audit(
        "commitment.outbox.enqueue",
        org_id,
        {
            "event_type": event_type,
            "business_trace_id": str(business_trace_id),
            "idempotency_key": str(idempotency_key),
            "status": payload.get("status", "completed"),
        },
    )
    from aios.integrations.arvo.publisher import enqueue_outbox

    await enqueue_outbox(
        event_type,
        payload,
        business_trace_id=str(business_trace_id),
        idempotency_key=idempotency_key,
    )
    _commitment_audit(
        "commitment.outbox.enqueued",
        org_id,
        {
            "event_type": event_type,
            "business_trace_id": str(business_trace_id),
            "idempotency_key": str(idempotency_key),
            "status": payload.get("status", "completed"),
        },
    )


async def process_commitment_at_risk(ctx, payload: dict, business_trace_id: str | None = None):
    """Run agent for commitment.at_risk and publish agent.action.completed via outbox."""
    from aios.config import settings

    if not settings.arvo_integration_enabled or not settings.arvo_base_url:
        return {"skipped": True, "reason": "integration disabled"}

    import uuid

    from aios.db.engine import async_session
    from aios.db.models import Agent
    from aios.db.rls import bind_session_rls, reset_rls_org_id
    from sqlalchemy import select

    org_id = payload.get("org_id") or payload.get("orgId") or ""
    finding_id = payload.get("finding_id") or payload.get("opportunity_id") or payload.get("id") or "unknown"
    business_trace_id = business_trace_id or payload.get("business_trace_id") or str(finding_id)
    _commitment_audit(
        "commitment.at_risk.received",
        org_id,
        {"finding_id": str(finding_id), "business_trace_id": str(business_trace_id), "has_org": bool(org_id)},
    )

    failed_payload = {
        "finding_id": str(finding_id),
        "org_id": org_id,
        "output": "",
        "reason": "",
        "status": "failed",
        "source_amounts": {},
    }
    # Bound trace before appending ":failed:" so truncation cannot collide with success key.
    failed_base = f"agent.action.completed:{str(business_trace_id)[:80]}"[:128]
    # ARVO reads top-level amounts as verified recovery; failure must not feed it.
    for amount_field in ("exposure_amount", "verified_amount", "recovery_amount", "currency"):
        if amount_field in payload:
            failed_payload["source_amounts"][amount_field] = payload[amount_field]

    agent = None
    if org_id:
        try:
            async with async_session() as s:
                rls_token = await bind_session_rls(s, org_id)
                try:
                    q = await s.execute(select(Agent).where(Agent.org_id == org_id, Agent.status == "active").limit(1))
                    agent = q.scalars().first()
                finally:
                    if rls_token is not None:
                        reset_rls_org_id(rls_token)
        except Exception:
            logger.exception("commitment.at_risk agent lookup failed")

    if not agent:
        logger.error(
            "commitment.at_risk skipped: no active agent for organization %s",
            org_id,
        )
        failed_payload["output"] = "no agent executed"
        failed_payload["reason"] = "no active agent"
        try:
            await _enqueue_commitment_outbox(
                "agent.action.completed",
                failed_payload,
                business_trace_id=str(business_trace_id),
                idempotency_key=f"{failed_base}:failed:{failed_payload['reason']}"[:128],
                org_id=org_id,
            )
        except Exception:
            logger.exception("publish failed agent.action.completed for no active agent failed")
            raise
        return {"skipped": True, "reason": "no active agent"}

    try:
        gov = agent.governance_config or {}
        is_auto = gov.get("autonomous") is True or gov.get("autonomy") == "autonomous"
        conv_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"commitment:{finding_id}:{business_trace_id}"))
        msg = f"Commitment at risk: {finding_id}. Details: {payload}. Trace {business_trace_id}. Provide action plan concise."
        if is_auto:
            from aios.core.autonomous_agent import AutonomousAgent
            auto = AutonomousAgent(agent)
            result_text = await auto.run(conv_id, msg)
        else:
            from aios.core.agent import AgentRuntime
            rt = AgentRuntime(agent)
            result_text = await rt.run(conv_id, msg)
    except Exception:
        logger.exception("commitment.at_risk agent execution failed")
        failed_payload["output"] = "agent execution failed"
        failed_payload["reason"] = "agent execution failed"
        try:
            await _enqueue_commitment_outbox(
                "agent.action.completed",
                failed_payload,
                business_trace_id=str(business_trace_id),
                idempotency_key=f"{failed_base}:failed:{failed_payload['reason']}"[:128],
                org_id=org_id,
            )
        except Exception:
            logger.exception("publish failed agent.action.completed after agent failure failed")
            raise
        raise

    try:
        from aios.db.models import AuditLog

        async with async_session() as s:
            rls_token = await bind_session_rls(s, org_id)
            try:
                s.add(AuditLog(
                    org_id=org_id,
                    action="agent.execution",
                    resource_type="agent",
                    resource_id=str(agent.id),
                    details={"business_trace_id": str(business_trace_id), "finding_id": str(finding_id), "event_type": "commitment.at_risk"},
                ))
                await s.commit()
            finally:
                if rls_token is not None:
                    reset_rls_org_id(rls_token)
    except Exception:
        logger.exception("commitment.at_risk execution audit failed")

    try:
        completed_payload = {
            "finding_id": str(finding_id),
            "org_id": org_id,
            "output": result_text[:2000],
            "agent_id": getattr(agent, "id", None) if agent else None,
        }
        # Forward only amounts actually received; ARVO cannot recalc without one.
        for amount_field in ("exposure_amount", "verified_amount", "recovery_amount", "currency"):
            if amount_field in payload:
                completed_payload[amount_field] = payload[amount_field]
        await _enqueue_commitment_outbox(
            "agent.action.completed",
            completed_payload,
            business_trace_id=str(business_trace_id),
            idempotency_key=f"agent.action.completed:{business_trace_id}"[:128],
            org_id=org_id,
        )
    except Exception:
        logger.exception("publish agent.action.completed failed")
        raise

    return {"finding_id": str(finding_id), "business_trace_id": str(business_trace_id), "output": result_text[:500]}


async def weekly_standup_job(ctx):
    """Monday 9h (cron daily, self-skips): post team progress to Slack team channels."""
    from datetime import date

    from sqlalchemy import select

    if date.today().weekday() != 0:
        return {"skipped": True, "reason": "not-monday"}
    from aios.core.meetings import post_to_slack, standup_text, team_week_stats
    from aios.core.sales_goals import month_progress
    from aios.db.backend import db_session
    from aios.db.models import Agent, ChannelConnection, Organization, Team

    posted, failed = 0, 0
    import asyncio as _aio

    async with db_session() as db:
        orgs = (await db.execute(select(Organization).where(Organization.is_active == True))).scalars().all()  # noqa: E712
    for org in orgs:
        # Background jobs: pass org_id for RLS-enabled mode.
        async with db_session(org_id=org.id) as db:
            conns = (await db.execute(select(ChannelConnection).where(
                ChannelConnection.org_id == org.id,
                ChannelConnection.channel_type == "slack",
                ChannelConnection.is_active == True,  # noqa: E712
                ChannelConnection.team_id != None,  # noqa: E711
            ))).scalars().all()
            # Batch the per-connection lookups: one query for teams, one for
            # managers, instead of 2N round-trips inside the loop.
            wanted = [c for c in conns
                      if isinstance(c.config or {}, dict) and not (c.config or {}).get("slack_1on1")]
            team_ids = {c.team_id for c in wanted if c.team_id}
            teams = {}
            if team_ids:
                teams = {t.id: t for t in (await db.execute(
                    select(Team).where(Team.id.in_(team_ids)))).scalars().all()}
            mgr_ids = {t.manager_agent_id for t in teams.values() if t.manager_agent_id}
            managers = {}
            if mgr_ids:
                managers = {a.id: a for a in (await db.execute(
                    select(Agent).where(Agent.id.in_(mgr_ids)))).scalars().all()}
            active = (await db.execute(
                select(Agent).where(Agent.org_id == org.id, Agent.status == "active")
            )).scalars().all()
            default_manager = active[0] if active else None
            seen_channels: set[str] = set()
            for conn in wanted:
                cfg = conn.config or {}
                channel = cfg.get("slack_channel_id", "")
                token = cfg.get("bot_token", "")
                team = teams.get(conn.team_id)
                if not team or not channel or not token:
                    continue
                # Collab channels have multiple connections (one per team) sharing
                # slack_channel_id; post standup once per channel to avoid spam.
                dedupe = f"{token[:12]}:{channel}"
                if dedupe in seen_channels:
                    continue
                seen_channels.add(dedupe)
                manager = managers.get(team.manager_agent_id) if team.manager_agent_id else None
                if manager is None:
                    manager = default_manager
                stats = await team_week_stats(db, org.id, team.id)
                try:
                    goal = await month_progress(db, org.id, team_id=team.id)
                except Exception:
                    goal = None
                text = standup_text(team.name, manager.name if manager else "-", stats, goal)
                # post_to_slack is sync urllib: keep it off the event loop.
                if await _aio.to_thread(post_to_slack, token, channel, text):
                    posted += 1
                else:
                    failed += 1
    return {"posted": posted, "failed": failed}


async def _post_team_reports(kind: str, year_month: str | None = None,
                             since=None, until=None) -> dict:
    """Build + post one summary report per org.

    Shared by weekly_report_job and monthly_report_job. Walks orgs → teams
    (via active slack connections), resolves each team's manager (falling
    back to the org's active agent in the single-agent setup), collects
    stats/goal/narrative + org-level window metrics, then posts one founder
    report per org — to the founder-office connection when wired, else the
    owner's 1:1 targets, else the first team channel.
    """
    from datetime import timedelta

    from aios.config import settings
    from aios.core.meetings import (
        founder_report_blocks,
        founder_report_text,
        founder_targets,
        summary_targets,
        human_slack_targets,
        manager_narrative,
        org_window_metrics,
        post_to_slack,
        report_targets,
        team_stats,
    )
    from aios.core.owner_notify import send_telegram
    from aios.core.sales_goals import month_progress
    from aios.db.backend import db_session
    from aios.db.models import Agent, ChannelConnection, Organization, Team
    from sqlalchemy import select

    posted, failed, no_manager, silent, summary_posted = 0, 0, 0, 0, 0
    import asyncio as _aio

    # Report window: weekly = previous completed Mon-Sun week (BRT);
    # monthly arrives with since/until = previous calendar month.
    if since is None or until is None:
        from aios.core.weekly_sales_report import completed_week

        since, until = completed_week()
    span = until - since
    prev_since, prev_until = since - span, since
    if kind == "weekly":
        window_label = f"semana de {since.date()} a {(until - timedelta(days=1)).date()}"
    else:
        window_label = f"mes de {since.strftime('%Y-%m')}"

    async with db_session() as db:
        orgs = (await db.execute(
            select(Organization).where(Organization.is_active == True)  # noqa: E712
        )).scalars().all()
    for org in orgs:
        # Background jobs: pass org_id for RLS-enabled mode.
        async with db_session(org_id=org.id) as db:
            conns = (await db.execute(select(ChannelConnection).where(
                ChannelConnection.org_id == org.id,
                ChannelConnection.channel_type == "slack",
                ChannelConnection.is_active == True,  # noqa: E712
            ))).scalars().all()
            if not conns:
                continue
            team_ids = {c.team_id for c in conns if c.team_id}
            teams = {}
            if team_ids:
                teams = {t.id: t for t in (await db.execute(
                    select(Team).where(Team.id.in_(team_ids)))).scalars().all()}
            mgr_ids = {t.manager_agent_id for t in teams.values() if t.manager_agent_id}
            managers = {}
            if mgr_ids:
                managers = {a.id: a for a in (await db.execute(
                    select(Agent).where(Agent.id.in_(mgr_ids)))).scalars().all()}
            # Single-agent setup: a team without its own manager reports
            # through the org's active agent.
            active = (await db.execute(
                select(Agent).where(Agent.org_id == org.id, Agent.status == "active")
            )).scalars().all()
            default_manager = active[0] if active else None

            entries = []
            for team in teams.values():
                manager = managers.get(team.manager_agent_id) if team.manager_agent_id else None
                if manager is None:
                    manager = default_manager
                if manager is None:
                    # No manager means no owner for the team and nobody to carry
                    # the remediation plan. Counted, not guessed around.
                    no_manager += 1
                    continue

                stats = await team_stats(db, org.id, team.id, days=7, since=since, until=until)
                try:
                    goal = await month_progress(db, org.id, year_month, team_id=team.id)
                except Exception:
                    logger.exception("report: goal progress failed for team %s", team.id)
                    goal = None
                # The manager narrates its own numbers. This is a full agent
                # run, so it costs an LLM call per team per week — that is the
                # point of the report, not a template.
                narrative = await manager_narrative(manager, team, stats, goal, kind)
                if not narrative:
                    silent += 1
                entries.append({
                    "name": team.name,
                    "stats": stats,
                    "goal": goal,
                    "narrative": narrative or "",
                })
            cur_m = await org_window_metrics(db, org.id, since, until)
            if not entries and not (cur_m["conversations"] or cur_m["messages"]
                                    or cur_m["created_count"] or cur_m["pending_total"]):
                continue
            prev_m = await org_window_metrics(db, org.id, prev_since, prev_until)
            try:
                org_goal = await month_progress(db, org.id, year_month)
            except Exception:
                logger.exception("report: org goal progress failed for %s", org.id)
                org_goal = None
            ytd_m = prev_ytd_m = None
            if kind != "weekly":
                from datetime import datetime as _dt

                ytd_m = await org_window_metrics(
                    db, org.id, _dt(since.year, 1, 1), until)
                prev_ytd_m = await org_window_metrics(
                    db, org.id, _dt(since.year - 1, 1, 1),
                    until.replace(year=since.year - 1))
            from aios.core.org_settings import resolve_locale as _resolve_locale

            _report_locale = await _resolve_locale(org.id, None, db)
            text = founder_report_text(
                kind, org.name, window_label, cur_m, prev_m, entries, org_goal,
                ytd=ytd_m, prev_ytd=prev_ytd_m, locale=_report_locale)
            targets = founder_targets(conns)
            founder_owned = bool(targets)
            if not targets:
                targets = await human_slack_targets(org.id)
            if not targets and teams:
                # No owner DM wired: fall back to the team channels.
                targets = report_targets(conns, next(iter(teams)))
            # Dashboard buttons only on the founder/owner target; team-room
            # fallback stays plain text.
            slack_base = settings.slack_public_base_url or settings.app_url
            blocks = (founder_report_blocks(text, slack_base, cur_m["pending"])
                      if founder_owned else None)
            for t in targets:
                # post_to_slack is sync urllib: keep it off the event loop.
                if await _aio.to_thread(post_to_slack, t["token"], t["channel"], text, blocks):
                    posted += 1
                else:
                    failed += 1
                    await send_telegram(org.id, text)
            # Summary scoreboard to #company-performance: same numbers, no
            # HITL item details, no narratives, no native buttons.
            stargets = summary_targets(conns)
            if stargets:
                stext = founder_report_text(
                    kind, org.name, window_label, cur_m, prev_m, entries, org_goal,
                    ytd=ytd_m, prev_ytd=prev_ytd_m, detail=False, locale=_report_locale)
                sblocks = founder_report_blocks(stext, slack_base, [])
                for t in stargets:
                    if await _aio.to_thread(post_to_slack, t["token"], t["channel"], stext, sblocks):
                        summary_posted += 1
                    else:
                        logger.warning("summary report post failed org=%s channel=%s",
                                       org.id, t["channel"])
    return {
        "kind": kind,
        "posted": posted,
        "failed": failed,
        "summary_posted": summary_posted,
        "teams_without_manager": no_manager,
        "teams_manager_silent": silent,
    }


async def slack_decide_job(ctx, org_id: str, verb: str, action_id: str, token: str,
                           channel_id: str, ts: str, blocks=None):
    """Slack HITL button decision, persisted via ARQ.

    Enqueued by the Slack webhook before acking (<3s budget); Redis holds
    the job across API restarts, unlike the old in-process BackgroundTask.
    Token/blocks ride in the job payload (internal queue only).
    """
    from aios.api.slack_webhook import _decide_and_update

    await _decide_and_update(org_id, verb, action_id, token, channel_id, ts, blocks or [])
    return {"action_id": action_id, "verb": verb}


async def weekly_report_job(ctx):
    """Monday 07:00 BRT / 10:00 UTC (cron daily, self-skips): founder weekly report."""
    from datetime import date

    if date.today().weekday() != 0:
        return {"skipped": True, "reason": "not-monday"}
    from aios.core.weekly_sales_report import completed_week, collect_week, _recommendations, render_pdf, send_pdf, smtp_configured
    from aios.config import settings
    from aios.db.backend import db_session
    from aios.db.models import Organization, User, WeeklySalesReport, WeeklySalesRecommendation
    from sqlalchemy import select
    start, end = completed_week()
    # Deliver the established Slack report independently before PDF work so
    # an SMTP/PDF problem cannot suppress the existing Slack delivery.
    slack = await _post_team_reports("weekly")
    created = sent = failed = unavailable = 0
    async with db_session() as db:
        orgs = (await db.execute(select(Organization).where(Organization.is_active == True))).scalars().all()  # noqa: E712
    for org in orgs:
        # Background jobs: pass org_id for RLS-enabled mode.
        async with db_session(org_id=org.id) as db:
            report = (await db.execute(select(WeeklySalesReport).where(
                WeeklySalesReport.org_id == org.id, WeeklySalesReport.week_start == start))).scalar_one_or_none()
            if report is None:
                payload = await collect_week(db, org.id, start, end)
                prior = (await db.execute(select(WeeklySalesReport).where(
                    WeeklySalesReport.org_id == org.id, WeeklySalesReport.week_start < start
                ).order_by(WeeklySalesReport.week_start.desc()).limit(1))).scalar_one_or_none()
                if prior:
                    prior_recs = (await db.execute(select(WeeklySalesRecommendation).where(
                        WeeklySalesRecommendation.org_id == org.id, WeeklySalesRecommendation.report_id == prior.id
                    ))).scalars().all()
                    payload["follow_up"] = [{"title": r.title, "tried": r.tried, "outcome": r.outcome,
                        "report_id": prior.id} for r in prior_recs]
                report = WeeklySalesReport(org_id=org.id, week_start=start, week_end=end, payload=payload)
                db.add(report); await db.flush()
                for rec in _recommendations(payload):
                    db.add(WeeklySalesRecommendation(org_id=org.id, report_id=report.id, **rec))
                await db.commit(); created += 1
            recipient = (org.extra_data or {}).get("weekly_report_email", "") if isinstance(org.extra_data, dict) else ""
            if not recipient:
                recipient = (await db.execute(select(User.email).where(User.org_id == org.id, User.role == "admin").order_by(User.created_at).limit(1))).scalar_one_or_none() or ""
            recs = (await db.execute(select(WeeklySalesRecommendation).where(
                WeeklySalesRecommendation.org_id == org.id, WeeklySalesRecommendation.report_id == report.id))).scalars().all()
            url = f"{settings.app_url.rstrip('/')}/dashboard/sales-reports/{report.id}"
            pdf = render_pdf(report.payload, [r.__dict__ for r in recs], url)
            if not recipient:
                report.email_status = "no-recipient"; unavailable += 1
            elif report.email_status == "sent":
                continue
            elif not await smtp_configured(org.id):
                report.email_status = "unavailable"; unavailable += 1
            elif await send_pdf(org.id, recipient, "Relatório semanal de vendas — AIOS", pdf, url):
                report.email_status = "sent"; sent += 1
            else:
                report.email_status = "failed"; failed += 1
            await db.commit()
    return {"kind": "weekly", "created": created, "email_sent": sent,
            "email_failed": failed, "email_unavailable": unavailable, "slack": slack}


async def monthly_report_job(ctx):
    """1st of month 07:00 BRT / 10:00 UTC (cron daily, self-skips): founder monthly report."""
    from datetime import date, timedelta

    if date.today().day != 1:
        return {"skipped": True, "reason": "not-first-of-month"}

    from aios.core.sales_goals import _month_bounds

    prev_month = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    start, end = _month_bounds(prev_month)
    return await _post_team_reports(
        "monthly", year_month=prev_month, since=start, until=end
    )


# ─── Night shift (read-only maintenance/reporting) ─────────────────────────

_NIGHT_SHIFT_SUBJOBS = (
    "security_scan",
    "stale_sweep",
    "integration_check",
    "memory_consolidation_report",
    "morning_digest",
)


def _ns_utcnow():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def _ns_iso(dt):
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is None:
        from datetime import timezone

        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


async def _ns_audit(db, org_id: str, action: str, details: dict, resource_id: str | None = None):
    """Best-effort audit: AuditLog row + audit_sink append. Never raises."""
    try:
        from aios.core.audit import log_audit

        await log_audit(
            db, org_id, action, "night_shift", resource_id=resource_id, details=details
        )
    except Exception:
        logger.warning("night_shift audit failed action=%s org=%s", action, org_id, exc_info=True)
    try:
        from aios.core.audit_sink import append

        append(org_id, action, {"resource_type": "night_shift", "resource_id": resource_id, **details})
    except Exception:
        logger.debug("night_shift audit_sink failed action=%s", action, exc_info=True)


async def _ns_security_event(db, org_id: str, event_type: str, payload: dict, severity: str = "medium"):
    """Best-effort SecurityEvent only for real findings."""
    try:
        from aios.governance.security import record_security_event

        await record_security_event(
            db,
            org_id=org_id,
            source="night_shift",
            event_type=event_type,
            severity=severity,
            payload=payload,
        )
        try:
            await db.commit()
        except Exception:
            await db.rollback()
    except Exception:
        logger.debug("night_shift security event failed type=%s", event_type, exc_info=True)


async def _ns_claimed(db, org_id: str, date_str: str) -> bool:
    """Idempotency claim: night_shift:{org_id}:{date}. Returns True if already claimed."""
    from sqlalchemy import select
    from aios.db.models import IntegrationEvent

    key = f"night_shift:{org_id}:{date_str}"
    try:
        existing = (await db.execute(
            select(IntegrationEvent.idempotency_key).where(IntegrationEvent.idempotency_key == key)
        )).first()
        if existing:
            return True
        from datetime import timedelta

        now = _ns_utcnow().replace(tzinfo=None)
        db.add(IntegrationEvent(
            idempotency_key=key,
            peer="night_shift",
            type="night_shift.run",
            payload={"org_id": org_id, "date": date_str},
            response={"status": "started"},
            expires_at=now + timedelta(days=30),
        ))
        await db.commit()
        return False
    except Exception:
        try:
            await db.rollback()
        except Exception:
            pass
        # Race or DB error: treat as claimed/unknown to avoid double-run.
        logger.warning("night_shift idempotency claim failed org=%s date=%s", org_id, date_str, exc_info=True)
        return True


async def _ns_mark_complete(db, org_id: str, date_str: str, summary: dict):
    from sqlalchemy import select
    from aios.db.models import IntegrationEvent

    key = f"night_shift:{org_id}:{date_str}"
    try:
        row = (await db.execute(
            select(IntegrationEvent).where(IntegrationEvent.idempotency_key == key)
        )).scalar_one_or_none()
        if row:
            row.response = {"status": "completed", "summary": summary}
            await db.commit()
    except Exception:
        try:
            await db.rollback()
        except Exception:
            pass
        logger.debug("night_shift mark complete failed org=%s", org_id, exc_info=True)


async def _night_shift_security_scan(db, org_id: str, since, now):
    from sqlalchemy import func, select
    from aios.governance.security import SecurityEvent, SecurityIncident

    summary = {
        "status": "ok",
        "window_hours": 24,
        "counts": {},
        "anomalies": [],
        "unknown": [],
    }
    try:
        # Naive bound for the naive TIMESTAMP column (same pattern as
        # memory_consolidation_report): tz-aware `since` makes asyncpg
        # reject the bind on Postgres.
        sec_events = (await db.execute(
            select(SecurityEvent.event_type, func.count(SecurityEvent.id))
            .where(SecurityEvent.org_id == org_id,
                   SecurityEvent.created_at >= since.replace(tzinfo=None))
            .group_by(SecurityEvent.event_type)
        )).all()
        summary["counts"]["security_events"] = {str(k): int(v) for k, v in sec_events}
        total_sec = sum(int(v) for _, v in sec_events)
        summary["counts"]["security_events_total"] = total_sec

        open_incidents = (await db.execute(
            select(SecurityIncident.severity, func.count(SecurityIncident.id))
            .where(SecurityIncident.org_id == org_id, SecurityIncident.status != "closed")
            .group_by(SecurityIncident.severity)
        )).all()
        summary["counts"]["open_incidents"] = {str(k): int(v) for k, v in open_incidents}

        auth_fail = sum(int(v) for k, v in sec_events if str(k) in {"security.auth.failure", "auth_failure"})
        cross_tenant = sum(int(v) for k, v in sec_events if "cross_tenant" in str(k))
        denied = sum(int(v) for k, v in sec_events if str(k) == "security.response.denied")
        if auth_fail:
            summary["anomalies"].append({"type": "auth_failures", "count": auth_fail, "severity": "medium"})
        if cross_tenant:
            summary["anomalies"].append({"type": "cross_tenant_blocks", "count": cross_tenant, "severity": "high"})
        if denied:
            summary["anomalies"].append({"type": "response_denied", "count": denied, "severity": "medium"})
        critical_open = sum(int(v) for k, v in open_incidents if str(k) == "critical")
        if critical_open:
            summary["anomalies"].append({"type": "critical_incidents_open", "count": critical_open, "severity": "critical"})

        # Vuln status unknown unless deterministic telemetry exists.
        vuln_events = sum(int(v) for k, v in sec_events if "vuln" in str(k))
        if vuln_events == 0:
            summary["unknown"].append("vulnerability_status:no_vuln_telemetry_24h")

        # Real findings -> SecurityEvent
        for a in summary["anomalies"]:
            await _ns_security_event(
                db, org_id,
                f"night_shift.finding.{a['type']}",
                {"count": a["count"], "window_hours": 24},
                severity=str(a.get("severity") or "medium"),
            )
    except Exception as exc:
        summary["status"] = "failed"
        summary["error"] = str(exc)[:300]
        raise
    return summary


async def _night_shift_stale_sweep(db, org_id: str, since, now):
    from datetime import timedelta

    from sqlalchemy import select
    from aios.core.signals import OPEN_STAGES
    from aios.db.models import CrmDeal
    from aios.governance.ocp import SharedTask

    stale_cutoff = now - timedelta(days=7)
    summary = {"status": "ok", "stale_deals": [], "stale_tasks": [], "counts": {}}
    try:
        deals = (await db.execute(
            select(CrmDeal).where(
                CrmDeal.org_id == org_id,
                CrmDeal.stage.in_(OPEN_STAGES),
            )
        )).scalars().all()
        for d in deals:
            reasons = []
            due = _ns_iso((d.extra_data or {}).get("next_follow_up"))
            raw_due = (d.extra_data or {}).get("next_follow_up")
            overdue = False
            if raw_due:
                try:
                    from datetime import datetime, timezone

                    dd = datetime.fromisoformat(str(raw_due))
                    if dd.tzinfo is None:
                        dd = dd.replace(tzinfo=timezone.utc)
                    overdue = dd <= now
                except Exception:
                    overdue = False
            if overdue:
                reasons.append("follow_up_overdue")
            if not raw_due:
                reasons.append("missing_next_follow_up")
            upd = d.updated_at
            if upd is not None:
                if getattr(upd, "tzinfo", None) is None:
                    from datetime import timezone

                    upd = upd.replace(tzinfo=timezone.utc)
                if upd <= stale_cutoff:
                    reasons.append("stale_updated_at")
            if reasons:
                summary["stale_deals"].append({
                    "deal_id": d.id,
                    "stage": d.stage,
                    "lead": d.lead_name or d.lead_email or d.lead_phone or d.id,
                    "reasons": sorted(set(reasons)),
                    "updated_at": _ns_iso(d.updated_at),
                    "next_follow_up": str(raw_due) if raw_due else None,
                })

        tasks = (await db.execute(
            select(SharedTask).where(
                SharedTask.org_id == org_id,
                SharedTask.status.not_in(("completed", "cancelled")),
            )
        )).scalars().all()
        for t in tasks:
            reasons = []
            due = t.deadline
            if due is not None:
                if getattr(due, "tzinfo", None) is None:
                    from datetime import timezone

                    due = due.replace(tzinfo=timezone.utc)
                if due <= now:
                    reasons.append("deadline_overdue")
            upd = t.updated_at
            if upd is not None:
                if getattr(upd, "tzinfo", None) is None:
                    from datetime import timezone

                    upd = upd.replace(tzinfo=timezone.utc)
                if upd <= stale_cutoff:
                    reasons.append("stale_updated_at")
            if reasons:
                summary["stale_tasks"].append({
                    "task_id": t.id,
                    "title": t.title,
                    "status": t.status,
                    "reasons": sorted(set(reasons)),
                    "deadline": _ns_iso(t.deadline),
                    "updated_at": _ns_iso(t.updated_at),
                })

        summary["counts"] = {
            "stale_deals": len(summary["stale_deals"]),
            "stale_tasks": len(summary["stale_tasks"]),
        }
    except Exception as exc:
        summary["status"] = "failed"
        summary["error"] = str(exc)[:300]
        raise
    return summary


async def _night_shift_integration_check(db, org_id: str, since, now):
    from datetime import timedelta

    from sqlalchemy import func, select
    from aios.db.models import ChannelConnection, IntegrationOutbox

    summary = {"status": "ok", "counts": {}, "issues": [], "unknown": []}
    try:
        # Explicitly no flush_outbox call. Read-only.
        stale_outbox = now.replace(tzinfo=None) - timedelta(hours=1)
        outbox_rows = (await db.execute(
            select(IntegrationOutbox.status, func.count(IntegrationOutbox.id))
            .where(IntegrationOutbox.peer.in_(["arvo", "night_shift"]) | (IntegrationOutbox.peer != None))  # noqa: E711
            .group_by(IntegrationOutbox.status)
        )).all()
        # Outbox is not org-scoped in model; report global counts as unknown-scope if any.
        summary["counts"]["outbox_by_status"] = {str(k): int(v) for k, v in outbox_rows}
        if outbox_rows:
            summary["unknown"].append("integration_outbox:not_org_scoped")

        stale_processing = (await db.execute(
            select(func.count(IntegrationOutbox.id)).where(
                IntegrationOutbox.status == "processing",
                IntegrationOutbox.updated_at <= stale_outbox,
            )
        )).scalar() or 0
        failed = sum(int(v) for k, v in outbox_rows if str(k) == "failed")
        summary["counts"]["outbox_stale_processing"] = int(stale_processing)
        if int(stale_processing):
            summary["issues"].append({"type": "outbox_stale_processing", "count": int(stale_processing)})
        if failed:
            summary["issues"].append({"type": "outbox_failed_exhausted", "count": int(failed)})

        channels = (await db.execute(
            select(ChannelConnection).where(ChannelConnection.org_id == org_id)
        )).scalars().all()
        inactive = []
        for c in channels:
            if not c.is_active:
                inactive.append({"id": c.id, "type": c.channel_type, "label": c.label or ""})
        summary["counts"]["channels_total"] = len(channels)
        summary["counts"]["channels_inactive"] = len(inactive)
        if inactive:
            summary["issues"].append({"type": "channels_inactive", "count": len(inactive), "items": inactive[:20]})
    except Exception as exc:
        summary["status"] = "failed"
        summary["error"] = str(exc)[:300]
        raise
    return summary


async def _night_shift_memory_consolidation_report(db, org_id: str, since, now):
    from sqlalchemy import func, select
    from aios.db.models import AgentLearning, AgentReflection, Skill

    summary = {"status": "ok", "counts": {}, "gaps": []}
    try:
        # Read-only report. No consolidation rerun.
        learnings_24h = (await db.execute(
            select(func.count(AgentLearning.id)).where(
                AgentLearning.org_id == org_id, AgentLearning.created_at >= since.replace(tzinfo=None)
            )
        )).scalar() or 0
        reflections_24h = (await db.execute(
            select(func.count(AgentReflection.id)).where(
                AgentReflection.org_id == org_id, AgentReflection.created_at >= since.replace(tzinfo=None)
            )
        )).scalar() or 0
        skills_total = (await db.execute(
            select(func.count(Skill.id)).where(Skill.org_id == org_id)
        )).scalar() or 0
        skills_draft = (await db.execute(
            select(func.count(Skill.id)).where(Skill.org_id == org_id, Skill.status == "draft")
        )).scalar() or 0
        summary["counts"] = {
            "learnings_24h": int(learnings_24h),
            "reflections_24h": int(reflections_24h),
            "skills_total": int(skills_total),
            "skills_draft": int(skills_draft),
        }
        if int(learnings_24h) == 0:
            summary["gaps"].append("no_learnings_24h")
        if int(reflections_24h) == 0:
            summary["gaps"].append("no_reflections_24h")
        if int(skills_draft) > 0:
            summary["gaps"].append("draft_skills_pending_review")
    except Exception as exc:
        summary["status"] = "failed"
        summary["error"] = str(exc)[:300]
        raise
    return summary


async def _night_shift_morning_digest(org_id: str, date_str: str, results: dict, failures: list):
    """Owner-only digest. Returns {sent, targets, text, reason}."""
    from aios.core.meetings import human_slack_targets, post_to_slack

    targets = await human_slack_targets(org_id, team_id="")
    lines = [f"*Night shift* — {date_str}"]
    if failures:
        lines.append(f":rotating_light: *{len(failures)} subjob(s) failed*")
        for name, err in failures[:10]:
            lines.append(f"• `{name}`: {str(err)[:140]}")
    else:
        lines.append("✅ Sem falhas de subjob")

    sec = results.get("security_scan") or {}
    stale = results.get("stale_sweep") or {}
    integ = results.get("integration_check") or {}
    mem = results.get("memory_consolidation_report") or {}
    lines.append("")
    lines.append("*Security*")
    lines.append(f"• events_24h={sec.get('counts',{}).get('security_events_total','unknown')} anomalies={len(sec.get('anomalies',[]))} unknown={len(sec.get('unknown',[]))}")
    for a in (sec.get("anomalies") or [])[:5]:
        lines.append(f"  - {a.get('type')}: {a.get('count')}")
    for u in (sec.get("unknown") or [])[:3]:
        lines.append(f"  - unknown: {u}")
    lines.append("*Stale sweep (no mutation)*")
    lines.append(f"• deals={stale.get('counts',{}).get('stale_deals','unknown')} tasks={stale.get('counts',{}).get('stale_tasks','unknown')}")
    lines.append("*Integrations (no mutation/flush)*")
    lines.append(f"• issues={len(integ.get('issues',[]))} inactive_channels={integ.get('counts',{}).get('channels_inactive','unknown')}")
    lines.append("*Memory report (no rerun)*")
    mc = mem.get("counts", {})
    lines.append(f"• learnings_24h={mc.get('learnings_24h','unknown')} reflections_24h={mc.get('reflections_24h','unknown')} skills_draft={mc.get('skills_draft','unknown')}")
    lines.append("")
    lines.append("_Read-only report. HITL required for any remediation._")

    text = "\n".join(lines)
    if not targets:
        return {"sent": 0, "targets": 0, "text": text, "reason": "no_owner_slack_dm"}
    sent = 0
    for t in targets:
        try:
            if await asyncio.to_thread(post_to_slack, t["token"], t["channel"], text):
                sent += 1
        except Exception:
            logger.warning("night_shift digest post failed org=%s channel=%s", org_id, t.get("channel"), exc_info=True)
    return {"sent": sent, "targets": len(targets), "text": text, "reason": None if sent else "post_failed"}


async def night_shift_job(ctx):
    """03:00 UTC read-only maintenance/reporting per org.

    Subjobs: security scan, stale sweep, integration check, memory consolidation report,
    morning digest. Failures isolated. No customer/deal/task/integration mutation.
    """
    from datetime import timedelta

    from sqlalchemy import select

    from aios.db.backend import db_session
    from aios.db.models import Organization

    now = _ns_utcnow()
    since = now - timedelta(hours=24)
    date_str = now.date().isoformat()
    org_reports = []
    totals = {"orgs": 0, "processed": 0, "skipped_idempotent": 0, "subjob_failures": 0}

    async with db_session() as db:
        orgs = (await db.execute(
            select(Organization).where(Organization.is_active == True)  # noqa: E712
        )).scalars().all()
    totals["orgs"] = len(orgs)

    for org in orgs:
        org_id = org.id
        org_result = {
            "org_id": org_id,
            "date": date_str,
            "status": "ok",
            "subjobs": {},
            "failures": [],
            "digest": None,
        }
        try:
            # Background jobs: pass org_id for RLS-enabled mode.
            async with db_session(org_id=org_id) as db:
                if await _ns_claimed(db, org_id, date_str):
                    totals["skipped_idempotent"] += 1
                    org_result["status"] = "skipped_idempotent"
                    org_reports.append(org_result)
                    continue
        except Exception as exc:
            totals["subjob_failures"] += 1
            org_result["status"] = "failed"
            org_result["failures"].append(["idempotency", str(exc)[:300]])
            org_reports.append(org_result)
            continue

        for subjob in _NIGHT_SHIFT_SUBJOBS:
            if subjob == "morning_digest":
                continue
            async with db_session(org_id=org_id) as db:
                await _ns_audit(db, org_id, f"night_shift.{subjob}.start", {"date": date_str, "subjob": subjob}, resource_id=date_str)
            try:
                async with db_session(org_id=org_id) as db:
                    if subjob == "security_scan":
                        res = await _night_shift_security_scan(db, org_id, since, now)
                    elif subjob == "stale_sweep":
                        res = await _night_shift_stale_sweep(db, org_id, since, now)
                    elif subjob == "integration_check":
                        res = await _night_shift_integration_check(db, org_id, since, now)
                    elif subjob == "memory_consolidation_report":
                        res = await _night_shift_memory_consolidation_report(db, org_id, since, now)
                    else:
                        res = {"status": "skipped", "reason": "unknown_subjob"}
                    await db.commit()
                org_result["subjobs"][subjob] = res
                async with db_session(org_id=org_id) as db:
                    await _ns_audit(db, org_id, f"night_shift.{subjob}.complete", {"date": date_str, "subjob": subjob, "status": res.get("status")}, resource_id=date_str)
            except Exception as exc:
                err = str(exc)[:300]
                logger.exception("night_shift subjob failed org=%s subjob=%s", org_id, subjob)
                org_result["subjobs"][subjob] = {"status": "failed", "error": err}
                org_result["failures"].append([subjob, err])
                totals["subjob_failures"] += 1
                async with db_session(org_id=org_id) as db:
                    await _ns_audit(db, org_id, f"night_shift.{subjob}.failed", {"date": date_str, "subjob": subjob, "error": err}, resource_id=date_str)
                try:
                    from aios.core.dead_letter import write_dlq

                    await write_dlq(
                        direction="outbound",
                        channel_type="night_shift",
                        job_name="aios.tasks.jobs.night_shift_job",
                        payload={"org_id": org_id, "date": date_str, "subjob": subjob},
                        error=f"night_shift.{subjob}: {err}",
                        org_id=org_id,
                    )
                except Exception:
                    logger.debug("night_shift DLQ write failed org=%s subjob=%s", org_id, subjob, exc_info=True)

        # Digest after subjobs; digest failure isolated.
        digest_res = None
        async with db_session(org_id=org_id) as db:
            await _ns_audit(db, org_id, "night_shift.morning_digest.start", {"date": date_str, "subjob": "morning_digest"}, resource_id=date_str)
        try:
            digest_res = await _night_shift_morning_digest(org_id, date_str, org_result["subjobs"], org_result["failures"])
            org_result["digest"] = digest_res
            if digest_res.get("reason") == "no_owner_slack_dm":
                async with db_session(org_id=org_id) as db:
                    await _ns_audit(db, org_id, "night_shift.morning_digest.no_target", {"date": date_str, "reason": "no_owner_slack_dm"}, resource_id=date_str)
            async with db_session(org_id=org_id) as db:
                await _ns_audit(db, org_id, "night_shift.morning_digest.complete", {"date": date_str, "subjob": "morning_digest", "sent": digest_res.get("sent"), "targets": digest_res.get("targets")}, resource_id=date_str)
        except Exception as exc:
            err = str(exc)[:300]
            logger.exception("night_shift digest failed org=%s", org_id)
            org_result["digest"] = {"sent": 0, "targets": 0, "reason": "digest_failed", "error": err}
            org_result["failures"].append(["morning_digest", err])
            totals["subjob_failures"] += 1
            async with db_session(org_id=org_id) as db:
                await _ns_audit(db, org_id, "night_shift.morning_digest.failed", {"date": date_str, "subjob": "morning_digest", "error": err}, resource_id=date_str)

        org_result["status"] = "ok" if not org_result["failures"] else "completed_with_failures"
        async with db_session(org_id=org_id) as db:
            await _ns_mark_complete(db, org_id, date_str, {
                "status": org_result["status"],
                "failures": org_result["failures"],
                "subjobs": {k: {"status": v.get("status"), "counts": v.get("counts")} for k, v in org_result["subjobs"].items()},
            })
        totals["processed"] += 1
        org_reports.append(org_result)

    logger.info("night_shift: %s", totals)
    return {"date": date_str, "totals": totals, "orgs": org_reports}


# ARQ worker function registry
async def verify_fleet_job(ctx, payload: dict):
    """Verify every active agent of an org in the background.

    Registered in the worker so the run outlives the dashboard request; progress
    is persisted by run_fleet_verification after each agent.
    """
    from aios.core.fleet_verify import run_fleet_verification

    return await run_fleet_verification(payload)


async def prospect_crawl_job(ctx, payload: dict | None = None):
    """ProspectCrawl map/scrape/crawl job (Fase 3 arq job)."""
    from aios.core.prospect_crawl import run_prospect_crawl

    return await run_prospect_crawl(payload or {})


async def owner_escalation_job(ctx):
    """Telegram copy for owner messages past their 15-min ack window."""
    from aios.core.owner_notify import escalate_due

    return {"escalated": await escalate_due()}


async def channel_sync_job(ctx, channel_id: str, is_active: bool):
    """Apply a channel start/stop requested by an API replica.

    Split deployments run the pollers in the gateway, so the API cannot call
    ``channel_mgr`` directly: that would start a second poller in the web
    process. This job is the single writer.
    """
    from aios.channels.manager import manager as channel_mgr

    if not is_active:
        await channel_mgr.stop_by_id(channel_id)
        return

    from sqlalchemy.orm import selectinload

    from aios.db.engine import async_session
    from aios.db.models import Agent, ChannelConnection, Team

    async with async_session() as db:
        # Background jobs: pass org_id for RLS-enabled mode when known.
        from aios.db.rls import bind_session_rls, reset_rls_org_id

        rls_token = await bind_session_rls(db, None)
        try:
            conn = await db.get(ChannelConnection, channel_id)
            if conn is None or not conn.is_active:
                await channel_mgr.stop_by_id(channel_id)
                return
            if rls_token is not None:
                reset_rls_org_id(rls_token)
                rls_token = await bind_session_rls(db, conn.org_id)
            agent_or_team = None
            if conn.agent_id:
                agent_or_team = await db.get(Agent, conn.agent_id)
            elif conn.team_id:
                agent_or_team = await db.get(
                    Team, conn.team_id, options=[selectinload(Team.agents)]
                )
            await channel_mgr.sync(conn, True, agent_or_team, db)
        finally:
            if rls_token is not None:
                reset_rls_org_id(rls_token)


def _hf_repo_candidates(referencia: str) -> list[str]:
    """HF dataset repos for a competencia (YYYY-MM), current month first."""
    import re as _re

    m = _re.match(r"^(\d{4})-(\d{2})$", referencia or "")
    if not m:
        return []
    y, mo = int(m.group(1)), int(m.group(2))
    py, pm = (y - 1, 12) if mo == 1 else (y, mo - 1)
    return [f"cnpjaberto/cnpj-dados-receita-brasil-{referencia}", f"cnpjaberto/cnpj-dados-receita-brasil-{py:04d}-{pm:02d}"]


def _hf_parquet_files(tree) -> list[dict]:
    """empresas + estabelecimentos parts from HF tree API payload."""
    return [
        x for x in (tree or [])
        if isinstance(x, dict) and x.get("type") == "file" and str(x.get("path", "")).endswith(".parquet")
        and x["path"].startswith(("empresas/", "estabelecimentos/", "municipios/"))
    ]


async def _hf_download_resumable(client, url: str, dest, size: int, deadline_ts: float) -> bool:
    """Stream to dest.name+'.part' with HTTP Range resume. False = deadline hit
    mid-file (partial kept for resume) or size mismatch. True = dest complete."""
    import time as _time

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size == size:
        return True
    tmp = dest.parent / (dest.name + ".part")
    have = tmp.stat().st_size if tmp.exists() else 0
    if have > size:
        tmp.unlink()
        have = 0
    if have and have == size:
        tmp.replace(dest)
        return True
    headers = {"Range": f"bytes={have}-"} if have else {}
    async with client.stream("GET", url, headers=headers) as resp:
        resp.raise_for_status()
        if have and resp.status_code == 200:
            have = 0  # server ignored Range: restart this file
        mode = "ab" if have else "wb"
        with open(tmp, mode) as fh:
            async for chunk in resp.aiter_bytes(1 << 20):
                fh.write(chunk)
                if _time.monotonic() > deadline_ts:
                    return False
    if tmp.exists() and tmp.stat().st_size == size:
        tmp.replace(dest)
        return True
    # Concurrent duplicate download may have completed/moved the file.
    return dest.exists() and dest.stat().st_size == size


async def _br_receita_import_job_inner(ctx, payload: dict | None = None):
    """Monthly Receita CNPJ import (preset CNAEs), fully self-provisioning.

    Stages (each chunked under the 300s job timeout via continuation enqueues):
    download — HF parquet parts (empresas/estabelecimentos) for the competencia
    into BR_RECEITA_DIR (default /tmp/br-receita, ephemeral OK: re-downloads
    monthly); import — run_receita_import with persisted cursor. Local mirror
    dirs with single empresas.parquet/estabelecimentos.parquet also accepted.
    Cleanup of the downloaded competencia dir after done unless BR_RECEITA_KEEP=1.
    """
    import os
    import shutil
    import time as _time
    from datetime import datetime, timezone
    from pathlib import Path

    import httpx

    from aios.core.br_empresas import run_receita_import

    payload = payload or {}
    _now = datetime.now(timezone.utc)
    _default_ref = _now.strftime("%Y-%m") if _now.day > 10 else (_now.replace(day=28) - __import__("datetime").timedelta(days=27)).strftime("%Y-%m")
    referencia = str(payload.get("referencia") or os.environ.get("BR_RECEITA_REFERENCIA") or _default_ref)
    stage = str(payload.get("stage") or "download")
    base_root = Path(os.environ.get("BR_RECEITA_DIR") or "/tmp/br-receita")
    base = base_root / referencia
    local_single = (base_root / "empresas.parquet").exists() and (base_root / "estabelecimentos.parquet").exists()

    if stage == "download" and not local_single:
        files = None
        used_repo = None
        for repo in _hf_repo_candidates(referencia):
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    r = await client.get(f"https://huggingface.co/api/datasets/{repo}/tree/main?recursive=true")
                    if r.status_code == 200:
                        files = _hf_parquet_files(r.json())
                        if files:
                            used_repo = repo
                            break
            except Exception:
                continue
        if not files:
            return {"error": f"HF dataset not found for competencia {referencia}", "referencia": referencia}
        t0 = _time.monotonic()
        # 90s budget: first invocation may run under a ~240s external exec cap
        # (Coolify scheduled task); continuations run in the ARQ worker (300s).
        # Range-resume makes small chunks cheap.
        deadline_ts = t0 + 90
        downloaded: list[str] = []
        async with httpx.AsyncClient(timeout=180, follow_redirects=True) as client:
            for f in files:
                dest = base / f["path"]
                if dest.exists() and dest.stat().st_size == int(f.get("size") or -1):
                    continue
                url = f"https://huggingface.co/datasets/{used_repo}/resolve/main/{f['path']}"
                done = await _hf_download_resumable(client, url, dest, int(f.get("size") or -1), deadline_ts)
                if not done:
                    from aios.tasks.queue import enqueue_job

                    await enqueue_job("br_receita_import_job", {"referencia": referencia, "stage": "download"})
                    return {"partial_download": True, "repo": used_repo, "baixados": downloaded, "referencia": referencia}
                downloaded.append(f["path"])
        stage = "import"

    parquet_dir = base_root if local_single else base
    result = await run_receita_import(parquet_dir=parquet_dir, referencia=referencia, max_seconds=1500)
    if result.get("partial"):
        from aios.tasks.queue import enqueue_job

        await enqueue_job("br_receita_import_job", {"referencia": referencia, "stage": "import"})
        return result
    if not local_single and os.environ.get("BR_RECEITA_KEEP") != "1":
        shutil.rmtree(base, ignore_errors=True)
    return result


async def br_receita_import_job(ctx, payload: dict | None = None):
    """Advisory-locked entry point: concurrent invocations (duplicate enqueues
    from triggers/retries) defer-requeue instead of racing the same .part
    files and DuckDB queries. Lock is PG session-level, held across the whole
    chunk; continuations enqueued by the inner job re-acquire after release."""
    payload = payload or {}
    referencia = str(payload.get("referencia") or "")
    lock_conn = None
    try:
        from sqlalchemy import text

        from aios.db.engine import engine

        if engine.dialect.name == "postgresql":
            lock_conn = await engine.connect()
            got = (
                await lock_conn.execute(
                    text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": f"br_import:{referencia}"}
                )
            ).scalar()
            if not got:
                await lock_conn.close()
                lock_conn = None
                from aios.tasks.queue import get_redis_pool

                pool = await get_redis_pool()
                await pool.enqueue_job("br_receita_import_job", payload, _defer_by=60)
                return {"already_running": True, "referencia": referencia}
        return await _br_receita_import_job_inner(ctx, payload)
    finally:
        if lock_conn is not None:
            try:
                await lock_conn.execute(
                    text("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": f"br_import:{referencia}"}
                )
            except Exception:
                pass
            await lock_conn.close()


async def br_archive_job(ctx, payload: dict | None = None):
    """Weekly BR base maintenance: suppression sweep, stale archive, purge."""
    from datetime import datetime, timezone

    from aios.core.br_empresas import _now, archive_stale_contatos, purge_archived, sweep_crm_suppression
    from aios.db.engine import async_session

    if datetime.now(timezone.utc).weekday() != 6:  # Sundays only (daily cron, self-skips)
        return {"skipped": True}
    now = _now()
    async with async_session() as db:
        swept = await sweep_crm_suppression(db)
        archived = 0
        while True:
            n = await archive_stale_contatos(db, now)
            archived += n
            if n < 5000:
                break
        purged = await purge_archived(db, now)
    return {"swept": swept, "archived": archived, "purged": purged}


def _cnpj_matriz(raiz: str) -> str:
    """14-digit matriz CNPJ for an 8-digit root (mod-11 check digits)."""
    base = (raiz or "")[:8].ljust(8, "0") + "0001"

    def _dv(nums: str, weights: list[int]) -> str:
        rest = sum(int(d) * w for d, w in zip(nums, weights)) % 11
        return "0" if rest < 2 else str(11 - rest)

    d1 = _dv(base, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    d2 = _dv(base + d1, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return base + d1 + d2


async def br_refresh_crawl_job(ctx, payload: dict | None = None):
    """Claim due BR empresas and re-enrich via BrEnrichTool (global cache write;
    org context only picks the oldest org for per-org suppression filtering of
    the returned list). Limit 10 keeps worst case inside the 300s job timeout
    (br_enrich self-caps ~20s/company)."""
    from sqlalchemy import select

    from aios.core.br_empresas import claim_due_empresas
    from aios.db.engine import async_session
    from aios.db.models import Organization
    from aios.tools.br_enrich import BrEnrichTool

    async with async_session() as db:
        org_id = (
            await db.execute(select(Organization.id).order_by(Organization.created_at).limit(1))
        ).scalar_one_or_none()
        if not org_id:
            return {"skipped": "no_org"}
        ids = await claim_due_empresas(db, worker_id="br_refresh", limit=10)
    tool = BrEnrichTool()
    tool._org_id = org_id
    results = []
    for raiz in ids:
        r = await tool.run(_cnpj_matriz(raiz), force=True)
        results.append({"raiz": raiz, "ok": r.get("ok"), "cached": r.get("cached")})
    return {"claimed": len(ids), "results": results}


async def br_enrich_leads_job(ctx, payload: dict | None = None):
    """Deterministic enrichment of seeded prospect deals (no LLM): runs
    BrEnrichTool per deal (cached base / site discovery / crawl), then writes
    contacts, socios, WhatsApp flags, completeness score and detailed notes
    back onto the deal. Chunked at 5 deals/invocation; self-enqueues the
    continuation. Guarantees depth even when the agent turn stalls."""
    from sqlalchemy import select
    from datetime import datetime

    from aios.core.br_empresas import _now

    payload = payload or {}
    org_id = str(payload.get("org_id") or "")
    batch = str(payload.get("batch") or "")
    if not org_id or not batch:
        return {"error": "org_id/batch required"}
    from aios.db.engine import async_session
    from aios.db.models import CrmDeal
    from aios.tools.br_enrich import BrEnrichTool
    from aios.tools.leads import LEAD_SOURCE

    max_attempts = 3
    async with async_session() as db:
        deals = (
            await db.execute(
                select(CrmDeal)
                .where(
                    CrmDeal.org_id == org_id,
                    CrmDeal.source == LEAD_SOURCE,
                    CrmDeal.extra_data["batch"].as_string() == batch,
                )
                .order_by(CrmDeal.created_at)
            )
        ).scalars().all()
    retryable = []
    now = _now()
    for deal in deals:
        state = (deal.extra_data or {}).get("enrichment") or {}
        attempts = int(state.get("attempts") or 0)
        processing_stale = False
        if state.get("status") == "processing":
            try:
                started = datetime.fromisoformat(str(state.get("started_at") or ""))
                processing_stale = (now - started).total_seconds() > 900
            except (TypeError, ValueError):
                processing_stale = True
        if state.get("status") == "complete" or (
            state.get("status") == "failed" and attempts >= max_attempts
        ):
            continue
        if state.get("status") == "processing" and not processing_stale:
            continue
        retryable.append(deal)
    work = retryable[:5]
    tool = BrEnrichTool()
    tool._org_id = org_id
    completed = failed = 0
    for deal in work:
        ex = dict(deal.extra_data or {})
        state = dict(ex.get("enrichment") or {})
        attempts = int(state.get("attempts") or 0) + (1 if state.get("status") != "processing" else 0)
        state.update({"status": "processing", "attempts": attempts,
                      "started_at": _now().isoformat(), "error": ""})
        ex["enrichment"] = state
        async with async_session() as db:
            d = await db.get(CrmDeal, deal.id)
            if d is None:
                continue
            d.extra_data = ex
            await db.commit()
        raiz = str(ex.get("cnpj_raiz") or "")
        if not raiz:
            state.update({"status": "failed", "error": "missing_cnpj_raiz",
                          "finished_at": _now().isoformat()})
            async with async_session() as db:
                d = await db.get(CrmDeal, deal.id)
                if d:
                    d.extra_data = {**(d.extra_data or {}), "enrichment": state}
                    await db.commit()
            failed += 1
            continue
        # force=True: re-crawl + re-validate phones even on cache hit — legacy
        # contatos carry validated=NULL and must earn the flag before listing.
        try:
            r = await tool.run(cnpj=raiz, force=True)
        except Exception as exc:
            r = {"ok": False, "error": str(exc)[:500]}
        if not r.get("ok"):
            state.update({"status": "failed" if attempts >= max_attempts else "retry",
                          "error": str(r.get("error") or "enrichment_failed")[:500],
                          "finished_at": _now().isoformat()})
            async with async_session() as db:
                d = await db.get(CrmDeal, deal.id)
                if d:
                    d.extra_data = {**(d.extra_data or {}), "enrichment": state}
                    await db.commit()
            failed += 1
            continue
        contacts = r.get("contacts") or []
        socios = r.get("socios") or []
        best_email = next((c for c in contacts if c.get("kind") == "email" and c.get("confidence") == "public_found"), None) \
            or next((c for c in contacts if c.get("kind") == "email"), None)
        # Strict: only validated phones may be listed — everything else hidden.
        _valid_phones = [c for c in contacts if c.get("kind") in ("phone", "whatsapp") and c.get("validated") is True]
        wa_contact = next((c for c in _valid_phones if c.get("whatsapp") is True), None)
        phone_contact = next((c for c in _valid_phones if c.get("kind") == "whatsapp"), None) \
            or next((c for c in _valid_phones if c.get("kind") == "phone"), None)
        website = str((r.get("company") or {}).get("website") or ex.get("website") or "")
        if r.get("site_verified") is False and (r.get("crawl") or {}).get("pages_fetched"):
            website = ""  # fetched pages rejected by strict matcher: homonym site, never list it
        score = min(100, 50 + (15 if best_email else 0) + (10 if phone_contact else 0)
                    + (10 if wa_contact else 0) + (10 if website else 0) + (15 if socios else 0))
        # base 50 = CNAE principal match (30) + UF match (20) already guaranteed by seed query
        missing = [label for label, cond in (
            ("email", bool(best_email)), ("telefone", bool(phone_contact)),
            ("website", bool(website)), ("socio", bool(socios)),
        ) if not cond]
        wa_txt = ("WhatsApp ativo (Business)." if wa_contact and wa_contact.get("whatsapp_business")
                  else "WhatsApp ativo." if wa_contact else "WhatsApp não confirmado.")
        socios_txt = "; ".join(f"{s.get('nome', '')} ({s.get('qualificacao', '')})" for s in socios) or "—"
        async with async_session() as db:
            d = await db.get(CrmDeal, deal.id)
            if d is None:
                continue
            d.lead_email = (best_email.get("value") or "") if best_email else ""
            if phone_contact:
                d.lead_phone = phone_contact.get("value") or ""
            else:
                d.lead_phone = ""  # no validated phone: show nothing
            ex2 = dict(d.extra_data or {})
            ex2["br_contatos"] = [
                {k: c.get(k) for k in ("kind", "value", "confidence", "source_url", "validated", "whatsapp", "whatsapp_business", "whatsapp_label")}
                for c in contacts
            ]
            ex2["socios"] = [{"nome": s.get("nome"), "qualificacao": s.get("qualificacao")} for s in socios]
            ex2["website"] = website
            ex2["research_completeness_score"] = score
            ex2["enriched_at"] = _now().isoformat()
            ex2["enrichment_source"] = "br_enrich_job"
            evidence = {
                "email": ({"status": "source_confirmed", "value": best_email.get("value"),
                           "source": best_email.get("source_url") or "Receita Federal",
                           "confidence": best_email.get("confidence")}
                          if best_email else {"status": "missing"}),
                "phone": ({"status": "validated", "value": phone_contact.get("value"),
                           "source": phone_contact.get("source_url"),
                           "confidence": phone_contact.get("confidence"),
                           "whatsapp": phone_contact.get("whatsapp")}
                          if phone_contact else {"status": "missing"}),
                "website": ({"status": "validated", "value": website,
                             "source": (r.get("crawl") or {}).get("source_url") or website,
                             "site_verified": r.get("site_verified") is True}
                            if website else {"status": "missing"}),
            }
            ex2["field_evidence"] = evidence
            ex2["enrichment"] = {"status": "complete", "attempts": attempts,
                                 "finished_at": _now().isoformat(), "error": ""}
            ex2["notes"] = (
                f"Enriquecido (br_enrich): sócios: {socios_txt}. Contatos na base: {len(contacts)}. {wa_txt} "
                + (f"Faltando: {', '.join(missing)}." if missing else "Completo.")
            )
            d.extra_data = ex2
            await db.commit()
        completed += 1
    async with async_session() as db:
        current = (await db.execute(select(CrmDeal).where(
            CrmDeal.org_id == org_id, CrmDeal.source == LEAD_SOURCE,
            CrmDeal.extra_data["batch"].as_string() == batch,
        ))).scalars().all()
    retry_pending = [d for d in current if (d.extra_data or {}).get("enrichment", {}).get("status") in ("pending", "retry")]
    if retry_pending:
        from aios.tasks.queue import enqueue_job

        await enqueue_job(
            "br_enrich_leads_job",
            {"org_id": org_id, "batch": batch,
             "agent_id": payload.get("agent_id") or "", "user_id": payload.get("user_id") or ""},
        )
        return {"partial": True, "processed": completed, "completed": completed,
                "failed": failed, "total": len(deals), "remaining": len(retry_pending)}
    # Deterministic enrichment complete: hand off to the LLM deep-dive turn
    # (web signals, decision-makers, score refinement) via a chained turn.
    if deals:
        if any((d.extra_data or {}).get("enrichment", {}).get("status") not in ("complete", "failed") for d in current):
            return {"partial": True, "processed": completed, "completed": completed,
                    "failed": failed, "total": len(deals)}
        try:
            enriched_deals = [
                d for d in current
                if (d.extra_data or {}).get("enrichment", {}).get("status") == "complete"
            ]
            if enriched_deals:
                await _enqueue_prospect_deep_dive(org_id, payload, batch, enriched_deals)
        except Exception:
            logger.exception("br_enrich_leads_job: deep-dive enqueue failed batch=%s", batch)
    return {"processed": completed, "completed": completed, "failed": failed, "total": len(deals)}


async def _enqueue_prospect_deep_dive(org_id: str, payload: dict, batch: str, deals) -> None:
    """Create the deep-dive conversation turn for a freshly enriched batch."""
    from sqlalchemy import select

    from aios.db.engine import async_session
    from aios.db.models import Conversation, Message
    from aios.tasks.queue import enqueue_task

    agent_id = str(payload.get("agent_id") or "")
    if not agent_id:
        return
    items = []
    for d in deals:
        ex = d.extra_data or {}
        flags = []
        if not (ex.get("website") or "").strip():
            flags.append("SEM SITE")
        if not (d.lead_phone or "").strip():
            flags.append("SEM FONE VALIDADO")
        tag = f" [{', '.join(flags)}]" if flags else ""
        items.append(f"{d.id} | {ex.get('cnpj_raiz', '')} | {d.lead_name}{tag}")
    text = (
        f"Deep-dive de prospecção do lote {batch}: os {len(deals)} leads abaixo já foram enriquecidos "
        "deterministicamente (base BR + site). Para CADA lead (máx. 4 tool calls por lead): "
        "confirme o site oficial (web_search/http_get se faltar), busque sinais recentes "
        "(lançamentos, obras iniciadas, vagas/contratações, notícias — web_search \"{empresa} lançamento OR vagas OR contratação\"), "
        "identifique decisores quando públicos (páginas de equipe/sobre do site) e atualize o lead com crm_update_deal "
        "(notes com achados+fontes, score ajustado justificado, llm_confidence 0-10 = seu grau de certeza). "
        "Leads marcados [SEM SITE]/[SEM FONE VALIDADO]: pesquise o site oficial (web_search \"{empresa} site oficial contato\") e "
        "PASSE a URL ao br_enrich(website=...) — é a ÚNICA forma de validar contatos novos (eles só entram na base após verificação); "
        "web_extract(urls=[...]) extrai contatos tipados com source_url das páginas (propostas — valide via br_enrich); "
        "email/telefone escritos direto via crm_update_deal são aceitos somente se já validados na base (senão o campo é ignorado). "
        "NÃO crie duplicados (lead_save só p/ empresa nova fora do seed). "
        "Termine exatamente com: lote pronto para revisão\n"
        + "\n".join(items)
    )
    async with async_session() as db:
        conv = (
            await db.execute(
                select(Conversation).where(
                    Conversation.org_id == org_id,
                    Conversation.channel == "web",
                    Conversation.external_id == f"leads-decode:{batch}",
                )
            )
        ).scalars().first()
        if conv is None:
            conv = Conversation(
                org_id=org_id, agent_id=agent_id, channel="web",
                external_id=f"leads-decode:{batch}",
            )
            db.add(conv)
            await db.flush()
        existing_user_message = (await db.execute(
            select(Message).where(
                Message.conversation_id == conv.id,
                Message.role == "user",
            ).order_by(Message.created_at.desc()).limit(1)
        )).scalars().first()
        assistant_exists = (await db.execute(
            select(Message.id).where(
                Message.conversation_id == conv.id,
                Message.role == "assistant",
            ).limit(1)
        )).scalar_one_or_none()
        if assistant_exists:
            return
        if existing_user_message is None:
            msg = Message(conversation_id=conv.id, role="user", content=text, org_id=org_id)
            db.add(msg)
            await db.commit()
            await db.refresh(msg)
        else:
            msg = existing_user_message
        conv_id, msg_id = conv.id, msg.id
    turn = {
        "message_id": msg_id, "conversation_id": conv_id, "text": text,
        "org_id": org_id, "user_id": str(payload.get("user_id") or ""),
    }
    job = await enqueue_task("aios.tasks.jobs.conversation_turn_job", turn)
    if job is None:
        from aios.core.dead_letter import write_dlq

        await write_dlq(
            direction="outbound", channel_type="api",
            job_name="aios.tasks.jobs.conversation_turn_job",
            payload={"args": [turn], "kwargs": {}},
            error="prospect deep-dive enqueue failed: redis unavailable",
            org_id=org_id, conversation_id=conv_id,
        )


FUNCTIONS = [
    br_receita_import_job,
    br_archive_job,
    br_refresh_crawl_job,
    br_enrich_leads_job,
    channel_sync_job,
    process_inbound,
    deliver_message,
    agent_run,
    run_shared_task_job,
    mission_tick_job,
    stale_shared_task_watchdog_job,
    conversation_turn_job,
    workflow_run_job,
    quota_alert_job,
    budget_alert_job,
    transcribe_voice_recording,
    download_voice_recording,
    process_commitment_at_risk,
    weekly_standup_job,
    slack_decide_job,
    weekly_report_job,
    monthly_report_job,
    event_consume_job,
    proactive_event_job,
    workday_job,
    night_shift_job,
    owner_escalation_job,
    verify_fleet_job,
    prospect_crawl_job,
]



async def template_status_reconcile_job(ctx, payload: dict | None = None):
    """Re-pull template status from Meta for anything stuck in review.

    Meta's review takes up to 24h and webhooks are dropped silently, so a
    webhook-only design leaves templates stuck in PENDING forever. Re-query any
    template that has been PENDING for a while, one connection at a time so a
    rate-limited WABA does not block the others.
    """
    from sqlalchemy import select
    from aios.db.backend import db_session
    from aios.core.meta_api import MetaAPIError
    from aios.db.models import WhatsappConnection, WhatsappTemplate
    from datetime import datetime, timedelta, timezone

    stale_before = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    async with db_session() as db:
        conns = (await db.execute(
            select(WhatsappConnection).where(WhatsappConnection.status == "verified")
        )).scalars().all()
    if not conns:
        return {"checked": 0}

    from aios.dashboard.app import _wa_meta_client, _wa_apply_meta_state

    checked = updated = 0
    for conn in conns:
        try:
            # Background jobs: pass org_id for RLS-enabled mode.
            async with db_session(org_id=conn.org_id) as db:
                pending = (await db.execute(
                    select(WhatsappTemplate).where(
                        WhatsappTemplate.org_id == conn.org_id,
                        WhatsappTemplate.status == "PENDING",
                        WhatsappTemplate.meta_template_id.is_not(None),
                        WhatsappTemplate.submitted_at.is_not(None),
                        WhatsappTemplate.submitted_at < stale_before,
                    )
                )).scalars().all()
                if not pending:
                    continue
                client = _wa_meta_client(conn)
                for tpl in pending:
                    checked += 1
                    try:
                        info = await client.get_template(tpl.meta_template_id)
                    except MetaAPIError:
                        # 80008 means we are being rate limited; stop this WABA and
                        # leave the rows PENDING for the next tick.
                        logger.warning("template reconcile rate-limited org=%s", conn.org_id)
                        break
                    _wa_apply_meta_state(tpl, info)
                    tpl.last_synced_at = now
                    updated += 1
                await db.commit()
        except Exception:
            logger.exception("template reconcile failed org=%s", conn.org_id)
            continue
    logger.info("template reconcile: checked=%d updated=%d", checked, updated)
    return {"checked": checked, "updated": updated}
