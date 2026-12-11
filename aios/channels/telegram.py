"""Telegram channel — long-poll getUpdates inbound, Bot API sendMessage outbound.

Uses the plain Bot HTTP API via httpx (already a dependency) instead of
python-telegram-bot, which was never installed: `import telegram` raised, so
`start()` could never open a poll loop and the channel received nothing while
the dashboard and the Pro plan both listed it as available.

Long-poll (getUpdates) by default, so no public TLS endpoint is required for
the tenant. Setting `public_base_url` + `telegram_webhook_secret` switches the
channel to the webhook in `aios/api/telegram_webhook.py` instead.
"""

import asyncio
import logging
import re
import time
from aios.config import settings
import uuid

import httpx

from aios.channels.base import Channel, OutboundMessage

logger = logging.getLogger(__name__)

_API = "https://api.telegram.org"
_POLL_TIMEOUT_S = 25  # Telegram caps long-poll at 30s; 25 leaves room for RTT
_MAX_MESSAGE_CHARS = 4096
_CHAT_MAX_CHARS = 1800  # beyond this, drop middle paragraphs (keep head+tail)
_FILLER_INTRO_PREFIXES = (
    "got it", "perfect", "great", "sure", "absolutely", "claro", "perfeito",
    "ótimo", "otimo", "boa pergunta", "good question",
)


def _plain_chat_text(text: str) -> str:
    """Make LLM markdown readable as plain Telegram text.

    Sends use no parse_mode, so **bold**/headers/backticks render literally
    (screenshot 2026-12-10: walls of text with asterisks). Strip markdown
    markers, drop repeated filler intro paragraphs (\"Perfect — I'll pull...\"
    x3), collapse blank-line runs, and middle-drop overlong replies keeping
    the opening + the final question/next step.
    """
    t = text or ""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t, flags=re.S)
    t = t.replace("*", "").replace("`", "")
    t = re.sub(r"^#{1,6}\s+", "", t, flags=re.M)
    paras = [p.strip() for p in re.split(r"\n\s*\n", t) if p.strip()]
    kept: list[str] = []
    filler_seen = False
    seen_norms: set[str] = set()
    for p in paras:
        kept_lines: list[str] = []
        for line in p.split("\n"):
            s = line.strip()
            if not s:
                continue
            norm = s.lower()
            # Exact-duplicate long lines anywhere in the reply (LLM
            # repetition loops emit the same sentence twice, screenshot
            # 2026-12-10) and repeated filler intros: keep only the first.
            if len(norm) >= 25 and norm in seen_norms:
                continue
            if len(norm) >= 25:
                seen_norms.add(norm)
            if any(norm.startswith(f) for f in _FILLER_INTRO_PREFIXES):
                if filler_seen:
                    continue
                filler_seen = True
            kept_lines.append(s)
        if kept_lines:
            kept.append("\n".join(kept_lines))
    out = "\n\n".join(kept)
    if len(out) > _CHAT_MAX_CHARS and len(kept) > 2:
        head: list[str] = []
        tail: list[str] = []
        hlen = tlen = 0
        i = 0
        while i < len(kept) and hlen + len(kept[i]) <= 650:
            head.append(kept[i])
            hlen += len(kept[i]) + 2
            i += 1
        j = len(kept)
        while j > i and tlen + len(kept[j - 1]) <= 950:
            j -= 1
            tail.insert(0, kept[j])
            tlen += len(kept[j]) + 2
        if head and tail and j > i:
            out = "\n\n".join(head) + "\n…\n" + "\n\n".join(tail)
        elif tail:
            out = "\n\n".join(tail)
    return out.strip() or (text or "").strip()

# Greeting-menu buttons per language — SAME pattern in every language,
# labels mirror the menu option text in autonomous_agent (_GREETING_MENU_*):
# 1 explore/know solution · 2 existing customer help (support) ·
# 3 pricing/proposal · 4 renewal/account (post-sale). A tap dispatches the
# label as the user's message; keyword routing maps it to the role.
_MENU_BUTTONS_BY_LANG = {
    "pt": [
        ("1\ufe0f\u20e3 Quero conhecer a solução", "menu:1"),
        ("2\ufe0f\u20e3 Já sou cliente e preciso de ajuda (suporte)", "menu:2"),
        ("3\ufe0f\u20e3 Quero preços e uma proposta", "menu:3"),
        ("4\ufe0f\u20e3 Renovação ou minha conta (pós-venda)", "menu:4"),
    ],
    "en": [
        ("1\ufe0f\u20e3 I want to explore the solution", "menu:1"),
        ("2\ufe0f\u20e3 I'm already a customer and need help (support)", "menu:2"),
        ("3\ufe0f\u20e3 I want pricing and a proposal", "menu:3"),
        ("4\ufe0f\u20e3 Renewal or my account (post-sale)", "menu:4"),
    ],
    "es": [
        ("1\ufe0f\u20e3 Quiero conocer la solución", "menu:1"),
        ("2\ufe0f\u20e3 Ya soy cliente y necesito ayuda (soporte)", "menu:2"),
        ("3\ufe0f\u20e3 Quiero precios y una propuesta", "menu:3"),
        ("4\ufe0f\u20e3 Renovación o mi cuenta (postventa)", "menu:4"),
    ],
}
_MENU_BUTTONS = _MENU_BUTTONS_BY_LANG["pt"]
_MENU_MARKERS = (
    ("responda com o número", "pt"),
    ("reply with the number", "en"),
    ("responde con el número", "es"),
)
_MENU_MARKER = _MENU_MARKERS[0][0]


def _inbound_text(msg: dict) -> str:
    """Any first message starts the chat — no /start needed: text, media
    caption, or a placeholder naming the media kind (photo/sticker/voice…)
    so the agent captures intent instead of silence on non-text contact."""
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if text:
        return text
    for kind in ("photo", "sticker", "voice", "video_note", "video", "document", "animation", "audio", "location", "contact", "poll"):
        if msg.get(kind):
            return f"[{kind} sent by customer]"
    return ""


def _menu_lang_for_text(text: str) -> str:
    low = (text or "").lower()
    for marker, lang in _MENU_MARKERS:
        if marker in low:
            return lang
    return "pt"


def _menu_reply_markup(text: str) -> dict | None:
    """Inline keyboard for the greeting-menu reply, in the menu's language."""
    low = (text or "").lower()
    lang = next((lg for m, lg in _MENU_MARKERS if m in low), None)
    if not lang:
        return None
    return {
        "inline_keyboard": [
            [{"text": label, "callback_data": data}]
            for label, data in _MENU_BUTTONS_BY_LANG[lang]
        ]
    }


def _menu_label_for_callback(data: str, menu_text: str = "") -> str:
    """Dispatch text for a menu tap: localized button label, emoji stripped."""
    try:
        idx = int(data.split(":", 1)[1]) - 1
    except (ValueError, IndexError):
        return ""
    buttons = _MENU_BUTTONS_BY_LANG.get(_menu_lang_for_text(menu_text), _MENU_BUTTONS)
    if not (0 <= idx < len(buttons)):
        return ""
    label = buttons[idx][0]
    return label.split(" ", 1)[1] if " " in label else label


class TelegramChannel(Channel):
    channel_type = "telegram"

    def __init__(self, connection=None, agent_or_team=None, db=None):
        self.connection = connection
        self.agent_or_team = agent_or_team
        self.db = db
        self._config = connection.config if connection else {}
        self._app = None
        self._running = False
        self._poll_task: asyncio.Task | None = None
        # Liveness for /health/ready: down | no_token | starting | running | webhook
        self._poll_state = "down"
        self._last_poll_ok = 0.0
        # Only process each update once. getUpdates returns the last 24h of
        # unacknowledged updates, so a restart replays them.
        self._seen: set[int] = set()

    def _ensure_token(self) -> str:
        """The bot token, or "" when unconfigured.

        delivery.py calls build() per send and gets a fresh instance, so start()
        at boot never reaches the object that actually delivers.
        """
        if self._app is not None:
            return self._app
        # telegram_token: the dashboard form/test JS sends that key name.
        token = (
            self._config.get("bot_token")
            or self._config.get("telegram_token")
            or self._config.get("token")
            or settings.telegram_bot_token
            or ""
        )
        if token.startswith("enc:"):
            # Built without channel_mgr.build (no decrypt pass): the stored
            # ciphertext is not a credential, unwrap it here too.
            from aios.core.secrets import decrypt_channel_config

            token = decrypt_channel_config({"bot_token": token})["bot_token"]
        if not token or token.startswith("enc:"):
            logger.warning("Telegram send skipped: bot_token not configured")
            return ""
        self._app = token
        return self._app

    def _resolve_chat(self, message: OutboundMessage) -> str:
        extra = message.extra_data or {}
        return str(
            extra.get("chat_id")
            or self._config.get("chat_id")
            or self._config.get("telegram_chat_id")
            or ""
        )

    async def send(self, message: OutboundMessage) -> str | None:
        chat_id = self._resolve_chat(message)
        if not chat_id:
            logger.warning("Telegram send skipped: no chat_id in extra_data or config")
            return None
        token = self._ensure_token()
        if not token:
            return None

        extra = message.extra_data or {}
        payload: dict = {"chat_id": chat_id, "text": _plain_chat_text(message.text)[:_MAX_MESSAGE_CHARS]}
        markup = extra.get("reply_markup") or _menu_reply_markup(message.text)
        if markup:
            payload["reply_markup"] = markup
        # reply_to_message_id threads the answer under the customer's question.
        if extra.get("reply_to_message_id"):
            payload["reply_to_message_id"] = extra["reply_to_message_id"]
        if extra.get("message_thread_id"):
            payload["message_thread_id"] = extra["message_thread_id"]

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{_API}/bot{token}/sendMessage", json=payload
                )
            data = resp.json()
        except Exception:
            logger.exception("Telegram transport error for chat %s", chat_id)
            raise

        if not data.get("ok"):
            # Raise so delivery.py's retry/DLQ applies instead of dropping.
            raise RuntimeError(f"telegram sendMessage failed: {data.get('description')}")
        return str(data.get("result", {}).get("message_id", ""))

    async def edit_message_text(self, chat_id: str, message_id: str, text: str) -> bool:
        """Edit a previously sent message in place (streaming replies)."""
        token = self._ensure_token()
        if not token or not chat_id or not message_id:
            return False
        payload: dict = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": _plain_chat_text(text)[:_MAX_MESSAGE_CHARS],
        }
        markup = _menu_reply_markup(text)
        if markup:
            payload["reply_markup"] = markup
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(f"{_API}/bot{token}/editMessageText", json=payload)
            data = resp.json()
        except Exception:
            logger.debug("telegram editMessageText transport error", exc_info=True)
            return False
        if data.get("ok"):
            return True
        desc = str(data.get("description") or "")
        if "not modified" in desc:
            return True
        logger.debug("telegram editMessageText failed: %s", desc)
        return False

    async def delete_message(self, chat_id: str, message_id: str) -> bool:
        """Delete a message the bot sent (retracting streamed drafts)."""
        token = self._ensure_token()
        if not token or not chat_id or not message_id:
            return False
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{_API}/bot{token}/deleteMessage",
                    json={"chat_id": chat_id, "message_id": message_id},
                )
            return bool(resp.json().get("ok"))
        except Exception:
            logger.debug("telegram deleteMessage transport error", exc_info=True)
            return False

    async def send_chat_action(self, chat_id: str) -> None:
        """Show the 'typing...' indicator (expires ~5s; caller refreshes)."""
        token = self._ensure_token()
        if not token or not chat_id:
            return
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{_API}/bot{token}/sendChatAction",
                json={"chat_id": chat_id, "action": "typing"},
            )

    async def test(self) -> dict:
        token = self._ensure_token()
        if not token:
            return {"ok": False, "message": "Missing bot token"}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(f"{_API}/bot{token}/getMe")
            data = resp.json()
            if not data.get("ok"):
                return {"ok": False, "message": data.get("description", "invalid token")}
            me = data.get("result", {})
            return {
                "ok": True,
                "message": f"Connected as @{me.get('username', 'bot')}",
                "details": {"id": me.get("id"), "username": me.get("username")},
            }
        except Exception as e:
            return {"ok": False, "message": str(e)}

    # ─── inbound long-poll ───

    async def start(self) -> None:
        token = self._ensure_token()
        if not token:
            # Never fail silently: an undecryptable/missing token used to
            # leave a dead channel that looked "started" while customers
            # got no replies (2026-12-10, repeated secret rotations).
            logger.error(
                "Telegram channel %s cannot start: bot_token missing/undecryptable "
                "— re-paste the token in dashboard Channels; supervisor will retry",
                getattr(self.connection, "id", ""),
            )
            self._poll_state = "no_token"
            self._running = True
            self._poll_task = asyncio.create_task(self._supervised_poll())
            return
        # Webhook mode is opt-in: it needs a public origin AND a secret Telegram
        # will echo back. Missing either and we keep polling, so a half-configured
        # deployment cannot silently stop receiving inbound messages.
        base = settings.public_base_url.rstrip("/")
        secret = settings.telegram_webhook_secret
        if base and secret and getattr(self.connection, "id", None):
            if await self._set_webhook(token, base, secret):
                self._poll_state = "webhook"
                logger.info("Telegram webhook mode enabled for %s", self.connection.id)
                return
            logger.warning("Telegram setWebhook failed; falling back to polling")
        self._running = True
        self._poll_state = "starting"
        self._poll_task = asyncio.create_task(self._supervised_poll())
        logger.info("Telegram poll loop started")

    async def _supervised_poll(self) -> None:
        """Restart the poll loop on lease loss/crash; retry token resolution
        when missing. Without supervision a dead poll task stayed dead until
        a customer complained."""
        backoff = 5.0
        while self._running:
            self._app = None  # re-resolve token each restart attempt
            token = self._ensure_token()
            if not token:
                self._poll_state = "no_token"
                logger.error(
                    "Telegram poll supervisor: bot_token unavailable for channel %s; retrying in 30s",
                    getattr(self.connection, "id", ""),
                )
                await asyncio.sleep(30)
                continue
            self._poll_state = "running"
            try:
                await self._poll_loop(token)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Telegram poll loop crashed (channel %s); restarting",
                    getattr(self.connection, "id", ""),
                )
            if not self._running:
                break
            self._poll_state = "down"
            logger.warning(
                "Telegram poll loop exited (channel %s); restarting in %.0fs",
                getattr(self.connection, "id", ""), backoff,
            )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)
        self._poll_state = "down"

    async def _set_webhook(self, token: str, base: str, secret: str) -> bool:
        url = f"{base}/api/telegram/webhook/{self.connection.id}"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{_API}/bot{token}/setWebhook",
                    json={
                        "url": url,
                        "secret_token": secret,
                        "allowed_updates": ["message", "callback_query"],
                    },
                )
            data = resp.json()
        except Exception:
            logger.exception("Telegram setWebhook transport error")
            return False
        if not data.get("ok"):
            logger.warning("Telegram setWebhook rejected: %s", data.get("description"))
            return False
        return True

    async def _handle_callback(self, cq: dict, token: str) -> None:
        """Front-desk menu tap -> dispatch the button label as the user's
        message (orchestrator keyword routing maps it to the specialist).
        Answer + strip the keyboard first so a second tap cannot re-fire;
        both are best-effort and never block the dispatch."""
        data = cq.get("data") or ""
        if not data.startswith("menu:"):
            return
        orig_msg = cq.get("message") or {}
        # Dispatch text is the localized plain label (no emoji prefix):
        # keyword routing in the orchestrator maps it to the chosen role.
        dispatch_text = _menu_label_for_callback(data, orig_msg.get("text", ""))
        if not dispatch_text:
            return
        chat = orig_msg.get("chat") or {}
        chat_id = chat.get("id")
        if not chat_id:
            return

        async def _best_effort(path: str, payload: dict) -> None:
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    await client.post(f"{_API}/bot{token}/{path}", json=payload)
            except Exception:
                logger.debug("telegram callback %s failed", path, exc_info=True)

        await _best_effort("answerCallbackQuery", {
            "callback_query_id": cq.get("id", ""),
            "text": dispatch_text,
        })
        if orig_msg.get("message_id"):
            await _best_effort("editMessageText", {
                "chat_id": chat_id,
                "message_id": orig_msg["message_id"],
                "text": f"{orig_msg.get('text', '')}\n\n→ {dispatch_text}",
            })

        from aios.core.dispatch import dispatch_inbound
        from aios.core.owner_notify import ack_notification

        await ack_notification(getattr(self.connection, "org_id", ""), "telegram", "telegram")
        await dispatch_inbound(
            channel_type="telegram",
            channel_connection_id=getattr(self.connection, "id", "") or "",
            conversation_id="",
            text=dispatch_text,
            user_id=str((cq.get("from") or {}).get("id", "")),
            extra_data={
                "chat_id": chat_id,
                "message_id": orig_msg.get("message_id"),
                "msg_id": f"telegram-cb:{cq.get('id', '')}",
                "chat_type": chat.get("type"),
                "username": (cq.get("from") or {}).get("username"),
                "from_name": (cq.get("from") or {}).get("first_name") or (cq.get("from") or {}).get("username") or "",
            },
        )

    async def stop(self) -> None:
        self._running = False
        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except (asyncio.CancelledError, Exception):
                pass
            self._poll_task = None

    async def _poll_loop(self, token: str) -> None:
        """Poll getUpdates and dispatch inbound messages to the agent.

        Retries on any transport error with a fixed 5s pause: a blip must not
        kill the only inbound path for the channel.
        """
        offset = 0
        from aios.core.dispatch import dispatch_inbound

        # One poller per bot token. gunicorn runs --workers 2, so the lifespan
        # started two of these for the same connection, both long-polling the
        # same bot and both receiving the same pending updates.
        lock_key = f"aios:telegram-poll:{token[-8:]}"
        owner = ""

        while self._running:
            pool = None
            try:
                from aios.tasks.queue import acquire_lease, get_redis_pool, renew_lease

                pool = await get_redis_pool()
            except Exception:
                logger.warning(
                    "Telegram poll lock unavailable; waiting (never poll unleased)", exc_info=True
                )
            if pool is None:
                # Polling without the lease guarantees 409 wars when another
                # process polls the same bot (local dev uvicorn vs prod).
                await asyncio.sleep(10)
                continue
            if pool is not None:
                if not owner:
                    owner = uuid.uuid4().hex[:8]
                    # 60s > the 25s long-poll, so a healthy holder never expires
                    # between cycles and a dead process loses the token in a minute.
                    if not await acquire_lease(pool, lock_key, owner, 60):
                        owner = ""
                        await asyncio.sleep(30)
                        continue
                elif not await renew_lease(pool, lock_key, owner, 60):
                    # Our lease vanished: we stalled past the TTL and another
                    # replica may own it now. Return and let the supervisor
                    # restart us (it re-acquires only after the holder's TTL).
                    owner = ""
                    logger.warning("Telegram poll lease lost; supervisor will restart loop")
                    return
            try:
                async with httpx.AsyncClient(timeout=_POLL_TIMEOUT_S + 10) as client:
                    resp = await client.get(
                        f"{_API}/bot{token}/getUpdates",
                        params={
                            "timeout": _POLL_TIMEOUT_S,
                            "offset": offset,
                            "allowed_updates": '["message", "callback_query"]',
                        },
                    )
                data = resp.json()
                if not data.get("ok"):
                    raise RuntimeError(data.get("description", "getUpdates failed"))
                self._last_poll_ok = time.monotonic()
                self._poll_state = "running"

                for update in data.get("result", []):
                    offset = update["update_id"] + 1
                    if update["update_id"] in self._seen:
                        continue
                    self._seen.add(update["update_id"])
                    if len(self._seen) > 1000:
                        self._seen = set(list(self._seen)[-500:])

                    cq = update.get("callback_query") or {}
                    if cq:
                        await self._handle_callback(cq, token)
                        continue

                    msg = update.get("message") or {}
                    chat = msg.get("chat") or {}
                    text = _inbound_text(msg)
                    if not text or not chat.get("id"):
                        continue

                    from aios.core.owner_notify import ack_notification
                    await ack_notification(
                        getattr(self.connection, "org_id", ""), "telegram", "telegram"
                    )
                    await dispatch_inbound(
                        channel_type="telegram",
                        channel_connection_id=getattr(self.connection, "id", "") or "",
                        conversation_id="",
                        text=text,
                        user_id=str(msg.get("from", {}).get("id", "")),
                        extra_data={
                            "chat_id": chat["id"],
                            "message_id": msg.get("message_id"),
                            # Provider-stable id so process_inbound dedups a
                            # redelivered update by channel_message_id.
                            "msg_id": f"telegram:{chat['id']}:{msg.get('message_id')}",
                            "chat_type": chat.get("type"),
                            "username": msg.get("from", {}).get("username"),
                            "from_name": msg.get("from", {}).get("first_name") or msg.get("from", {}).get("username") or "",
                        },
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("Telegram poll error", exc_info=True)
                await asyncio.sleep(5)

        # Leave cleanly: only drop the lease if it is still ours.
        if owner and pool is not None:
            try:
                from aios.tasks.queue import release_lease

                await release_lease(pool, lock_key, owner)
            except Exception:
                pass