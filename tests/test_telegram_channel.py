"""Telegram was advertised in the dashboard and the Pro plan but had no inbound
path at all: it imported `python-telegram-bot`, which was never a dependency, so
`import telegram` raised and `start()` could never open a poll loop. Outbound
had the same shape — it built a `Bot` object and called it without
`initialize()`.

The channel now uses the plain Bot HTTP API via httpx, which is already a
dependency: long-poll `getUpdates` inbound, `sendMessage` outbound.
"""

import asyncio

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from aios.channels.base import OutboundMessage
from aios.channels.telegram import TelegramChannel


class _Conn:
    def __init__(self, **cfg):
        self.id = "conn-1"
        self.config = cfg


def _http(payload, status=200):
    resp = MagicMock()
    resp.json = MagicMock(return_value=payload)
    resp.status_code = status
    resp.raise_for_status = MagicMock()
    post = AsyncMock(return_value=resp)
    get = AsyncMock(return_value=resp)
    client = MagicMock()
    client.post = post
    client.get = get
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm, post, get


def _poll_client(payloads, on_call=None):
    """httpx client that returns each payload in turn, then keeps answering.

    The loop must be stopped from the mock: an AsyncMock never yields to the
    event loop, so a `wait_for` timeout could not fire and the test would spin.
    """
    seq = list(payloads)

    async def _get(*a, **k):
        payload = seq.pop(0) if len(seq) > 1 else seq[0]
        if on_call:
            on_call()
        resp = MagicMock()
        resp.json = MagicMock(return_value=payload)
        return resp

    client = MagicMock()
    client.get = _get
    client.post = AsyncMock()
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


@pytest.mark.asyncio
async def test_telegram_send_uses_the_bot_api():
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    cm, post, _ = _http({"ok": True, "result": {"message_id": 55}})
    with patch("httpx.AsyncClient", return_value=cm):
        mid = await ch.send(
            OutboundMessage("c1", "hi", "conn-1", {"chat_id": 123, "reply_to_message_id": 9})
        )
    assert mid == "55"
    assert "bot123:ABC/sendMessage" in post.await_args[0][0]
    body = post.await_args[1]["json"]
    assert str(body["chat_id"]) == "123"  # normalised to str for the Bot API
    assert body["reply_to_message_id"] == 9


@pytest.mark.asyncio
async def test_telegram_send_raises_on_api_error():
    """A raise, not a silent None: delivery.py's retry/DLQ must apply."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    cm, _, _ = _http({"ok": False, "description": "chat not found"})
    with patch("httpx.AsyncClient", return_value=cm):
        with pytest.raises(RuntimeError):
            await ch.send(OutboundMessage("c1", "hi", "conn-1", {"chat_id": 1}))


@pytest.mark.asyncio
async def test_telegram_send_without_token_is_a_skip_not_a_crash():
    ch = TelegramChannel(connection=_Conn())
    assert await ch.send(OutboundMessage("c1", "hi", "conn-1", {"chat_id": 1})) is None


@pytest.mark.asyncio
async def test_telegram_no_longer_imports_a_missing_package():
    """`import telegram` raised because python-telegram-bot is not a dependency,
    so the old send() and start() could never run."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    cm, _, _ = _http({"ok": True, "result": {"message_id": 1}})
    with patch("httpx.AsyncClient", return_value=cm):
        assert await ch.send(OutboundMessage("c1", "hi", "conn-1", {"chat_id": 1})) == "1"


@pytest.mark.asyncio
async def test_telegram_poll_loop_dispatches_inbound():
    """start() was `pass`, so inbound never existed. This proves a message in
    getUpdates reaches dispatch_inbound."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    batch = {
        "ok": True,
        "result": [
            {
                "update_id": 10,
                "message": {
                    "message_id": 3,
                    "chat": {"id": 777, "type": "private"},
                    "from": {"id": 42, "username": "ana"},
                    "text": "quero orcamento",
                },
            }
        ],
    }
    dispatched = []

    async def _fake_dispatch(**kw):
        dispatched.append(kw)
        ch._running = False

    cm = _poll_client([batch], on_call=lambda: setattr(ch, "_running", False))
    pool = MagicMock()
    pool.set = AsyncMock(return_value=True)
    pool.delete = AsyncMock()
    with patch("httpx.AsyncClient", return_value=cm), patch(
        "aios.core.dispatch.dispatch_inbound", _fake_dispatch
    ), patch("aios.tasks.queue.get_redis_pool", AsyncMock(return_value=pool)):
        ch._running = True
        await asyncio.wait_for(ch._poll_loop("123:ABC"), timeout=5)

    assert dispatched, "getUpdates result never reached dispatch_inbound"
    assert dispatched[0]["text"] == "quero orcamento"
    assert dispatched[0]["extra_data"]["chat_id"] == 777
    assert dispatched[0]["user_id"] == "42"
    # the reply must be able to find its way back to the same chat
    assert dispatched[0]["channel_connection_id"] == "conn-1"
    assert dispatched[0]["extra_data"]["from_name"] == "ana"  # username fallback


@pytest.mark.asyncio
async def test_telegram_poll_loop_skips_replayed_updates():
    """getUpdates returns the last 24h unacknowledged, so a restart replays
    them; without _seen the customer is answered twice."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    ch._seen = {10}
    batch = {
        "ok": True,
        "result": [
            {
                "update_id": 10,
                "message": {"message_id": 3, "chat": {"id": 1}, "from": {"id": 1}, "text": "x"},
            }
        ],
    }
    dispatched = []

    async def _dispatch(**kw):
        dispatched.append(kw)

    cm = _poll_client([batch], on_call=lambda: setattr(ch, "_running", False))
    pool = MagicMock()
    pool.set = AsyncMock(return_value=True)
    pool.delete = AsyncMock()
    with patch("httpx.AsyncClient", return_value=cm), patch(
        "aios.core.dispatch.dispatch_inbound", _dispatch
    ), patch("aios.tasks.queue.get_redis_pool", AsyncMock(return_value=pool)):
        ch._running = True
        await asyncio.wait_for(ch._poll_loop("123:ABC"), timeout=5)
    assert not dispatched, "a replayed update was dispatched again"


@pytest.mark.asyncio
async def test_telegram_poll_loop_survives_a_transport_error():
    """A blip must not kill the only inbound path for the channel."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    calls = {"n": 0}

    async def _boom(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("network down")
        ch._running = False
        resp = MagicMock()
        resp.json = MagicMock(return_value={"ok": True, "result": []})
        return resp

    client = MagicMock()
    client.get = _boom
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)

    _pool = MagicMock()
    _pool.set = AsyncMock(return_value=True)
    _pool.delete = AsyncMock()
    _pool.eval = AsyncMock(return_value=1)
    with patch("httpx.AsyncClient", return_value=cm), patch(
        "asyncio.sleep", AsyncMock()
    ), patch("aios.tasks.queue.get_redis_pool", AsyncMock(return_value=_pool)):
        ch._running = True
        await asyncio.wait_for(ch._poll_loop("123:ABC"), timeout=5)

    assert calls["n"] >= 2, "the loop gave up after one transport error"


@pytest.mark.asyncio
async def test_telegram_start_without_token_supervises_and_retries():
    """Token missing/undecryptable must not silently dead-end the channel:
    start() launches the supervisor, state reports no_token for health."""
    ch = TelegramChannel(connection=_Conn())
    await ch.start()
    try:
        assert ch._poll_task is not None
        assert ch._poll_state == "no_token"
    finally:
        await ch.stop()


@pytest.mark.asyncio
async def test_telegram_supervisor_restarts_poll_loop():
    """Lease loss/crash must not permanently kill polling: the supervisor
    re-enters _poll_loop until stop() is called."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    calls = []

    async def _fake_loop(token):
        calls.append(token)
        if len(calls) >= 3:
            ch._running = False

    ch._poll_loop = _fake_loop

    import aios.channels.telegram as tg

    real_sleep = tg.asyncio.sleep

    async def _fast_sleep(_s):
        return None

    tg.asyncio.sleep = _fast_sleep
    try:
        await ch.start()
        await asyncio.wait_for(ch._poll_task, timeout=5)
    finally:
        tg.asyncio.sleep = real_sleep
        await ch.stop()
    assert len(calls) == 3


def test_channels_health_reports_dead_poll(monkeypatch):
    """Readiness must go down when a started telegram poll loop is dead,
    and stay ok when running fresh / absent / in boot grace."""
    import time as _time
    from types import SimpleNamespace

    import aios.main as main_mod
    from aios.channels.manager import manager as _cm

    monkeypatch.setattr(main_mod, "_PROCESS_STARTED_AT", _time.monotonic() - 1000)
    orig = dict(_cm._instances)
    try:
        _cm._instances = {}
        assert main_mod._channels_health() == "ok"

        _cm._instances = {"c1": SimpleNamespace(channel_type="telegram", _poll_state="no_token", _last_poll_ok=0.0)}
        assert main_mod._channels_health() == "down"

        _cm._instances = {"c1": SimpleNamespace(
            channel_type="telegram", _poll_state="running", _last_poll_ok=_time.monotonic())}
        assert main_mod._channels_health() == "ok"

        _cm._instances = {"c1": SimpleNamespace(
            channel_type="telegram", _poll_state="running", _last_poll_ok=_time.monotonic() - 9999)}
        assert main_mod._channels_health() == "down"

        _cm._instances = {"c1": SimpleNamespace(channel_type="telegram", _poll_state="webhook", _last_poll_ok=0.0)}
        assert main_mod._channels_health() == "ok"

        # Deploy-swap lease handover: never-polled but within 360s grace -> ok.
        monkeypatch.setattr(main_mod, "_PROCESS_STARTED_AT", _time.monotonic() - 200)
        _cm._instances = {"c1": SimpleNamespace(channel_type="telegram", _poll_state="running", _last_poll_ok=0.0)}
        assert main_mod._channels_health() == "ok"

        # no_token inside 30s grace -> ok; past it -> down (covered above).
        monkeypatch.setattr(main_mod, "_PROCESS_STARTED_AT", _time.monotonic() - 10)
        _cm._instances = {"c1": SimpleNamespace(channel_type="telegram", _poll_state="no_token", _last_poll_ok=0.0)}
        assert main_mod._channels_health() == "ok"
    finally:
        _cm._instances = orig


@pytest.mark.asyncio
async def test_telegram_test_accepts_dashboard_form_key_and_enc_token():
    """Regression (screenshot): the edit form held `enc:...` in a field named
    config_telegram_token, the test JS sent it as `telegram_token`, and
    test() looked only for `bot_token` -> "Missing bot token"."""
    from aios.core.secrets import encrypt_channel_config

    enc = encrypt_channel_config({"bot_token": "123:ABC"})["bot_token"]
    ch = TelegramChannel(connection=_Conn(telegram_token=enc))
    cm, _, get = _http({"ok": True, "result": {"id": 9187809372, "username": "AiosTestingBot"}})
    with patch("httpx.AsyncClient", return_value=cm):
        result = await ch.test()
    assert result["ok"] is True
    assert result["message"] == "Connected as @AiosTestingBot"
    assert "bot123:ABC/getMe" in get.await_args[0][0]


@pytest.mark.asyncio
async def test_channels_test_endpoint_maps_telegram_form_keys(auth_client):
    """POST /api/channels/test with the keys the dashboard JS actually sends."""
    from aios.core.secrets import encrypt_channel_config

    enc = encrypt_channel_config({"bot_token": "123:ABC"})["bot_token"]
    cm, _, get = _http({"ok": True, "result": {"id": 9187809372, "username": "AiosTestingBot"}})
    with patch("httpx.AsyncClient", return_value=cm):
        resp = await auth_client.post(
            "/api/channels/test",
            json={
                "channel_type": "telegram",
                "config": {"telegram_token": enc, "telegram_chat_id": "999"},
            },
        )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert "bot123:ABC/getMe" in get.await_args[0][0]


@pytest.mark.asyncio(loop_scope="function")
async def test_dashboard_channel_edit_shows_plaintext_not_ciphertext(async_client, test_session, test_user):
    """Edit form must render the decrypted token (not `enc:...`) and must
    not persist plaintext back to the DB row."""
    import jwt
    from datetime import datetime, timedelta, timezone

    from aios.config import settings
    from aios.core.secrets import encrypt_channel_config
    from aios.db.models import ChannelConnection

    ch = ChannelConnection(
        org_id=test_user.org_id,
        channel_type="telegram",
        label="Agent Test",
        config=encrypt_channel_config({"bot_token": "123:ABC"}),
        is_active=True,
    )
    test_session.add(ch)
    await test_session.commit()
    await test_session.refresh(ch)

    tok = jwt.encode(
        {"sub": test_user.id, "org": test_user.org_id, "type": "access",
         "iat": datetime.now(timezone.utc),
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    async_client.cookies.set("aios_token", tok)
    resp = await async_client.get(f"/dashboard/channels/{ch.id}/edit")
    assert resp.status_code == 200
    assert "123:ABC" in resp.text
    assert "enc:" not in resp.text

    await test_session.refresh(ch)
    assert ch.config["bot_token"].startswith("enc:")

@pytest.mark.asyncio
async def test_telegram_send_attaches_menu_keyboard():
    """Front-desk menu reply gets inline buttons; normal replies don't."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    menu = "Olá! Como posso te ajudar hoje?\n\nResponda com o número ou me conte o que você precisa."
    cm, post, _ = _http({"ok": True, "result": {"message_id": 7}})
    with patch("httpx.AsyncClient", return_value=cm):
        await ch.send(OutboundMessage("c1", menu, "conn-1", {"chat_id": 123}))
    body = post.await_args[1]["json"]
    kb = body["reply_markup"]["inline_keyboard"]
    assert [row[0]["callback_data"] for row in kb] == ["menu:1", "menu:2", "menu:3", "menu:4"]

    cm, post, _ = _http({"ok": True, "result": {"message_id": 8}})
    with patch("httpx.AsyncClient", return_value=cm):
        await ch.send(OutboundMessage("c1", "resposta normal", "conn-1", {"chat_id": 123}))
    assert "reply_markup" not in post.await_args[1]["json"]


@pytest.mark.asyncio
async def test_telegram_poll_callback_dispatches_menu_label():
    """A menu tap (callback_query) dispatches the button label as the
    user's message, with a stable dedup id, and stops the spinner."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    batch = {
        "ok": True,
        "result": [{
            "update_id": 77,
            "callback_query": {
                "id": "cb1",
                "data": "menu:2",
                "from": {"id": 42, "username": "ana"},
                "message": {
                    "message_id": 9,
                    "chat": {"id": 777, "type": "private"},
                    "text": "Olá! Como posso te ajudar hoje?\n\nResponda com o número ou me conte o que você precisa.",
                },
            },
        }],
    }
    dispatched = []

    async def _fake_dispatch(**kw):
        dispatched.append(kw)

    sent_posts = []

    async def _get(*a, **k):
        ch._running = False
        return MagicMock(json=MagicMock(return_value=batch))

    async def _post(*a, **k):
        sent_posts.append((a, k))
        return MagicMock(json=MagicMock(return_value={"ok": True}))

    client = MagicMock()
    client.get = _get
    client.post = _post
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)

    pool = MagicMock()
    pool.set = AsyncMock(return_value=True)
    with patch("httpx.AsyncClient", return_value=cm), patch(
        "aios.core.dispatch.dispatch_inbound", _fake_dispatch
    ), patch("aios.tasks.queue.get_redis_pool", AsyncMock(return_value=pool)):
        ch._running = True
        await asyncio.wait_for(ch._poll_loop("123:ABC"), timeout=5)

    assert dispatched, "callback tap never dispatched"
    d = dispatched[0]
    assert d["text"] == "Já sou cliente e preciso de ajuda (suporte)"
    assert d["user_id"] == "42"
    assert d["extra_data"]["msg_id"] == "telegram-cb:cb1"
    assert d["extra_data"]["chat_id"] == 777
    paths = [p[0][0].rsplit("/", 1)[-1] for p in sent_posts]
    assert "answerCallbackQuery" in paths and "editMessageText" in paths


@pytest.mark.asyncio
async def test_telegram_send_attaches_localized_menu_keyboards():
    """EN/ES menus follow the PT pattern AND get buttons in their language."""
    from aios.channels.telegram import _menu_reply_markup

    en = _menu_reply_markup("Hi! How can I help you today?\n\nReply with the number or tell me what you need.")
    assert en and "explore the solution" in en["inline_keyboard"][0][0]["text"]
    assert en["inline_keyboard"][3][0]["text"].endswith("(post-sale)")
    es = _menu_reply_markup("¡Hola! ¿Cómo puedo ayudarte hoy?\n\nResponde con el número o dime qué necesitas.")
    assert es and "soporte" in es["inline_keyboard"][1][0]["text"]
    assert es["inline_keyboard"][3][0]["text"].endswith("(postventa)")
    assert _menu_reply_markup("resposta normal") is None


@pytest.mark.asyncio
async def test_telegram_poll_callback_en_dispatches_en_label():
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    batch = {
        "ok": True,
        "result": [{
            "update_id": 78,
            "callback_query": {
                "id": "cb2",
                "data": "menu:3",
                "from": {"id": 42, "username": "ana"},
                "message": {
                    "message_id": 10,
                    "chat": {"id": 777, "type": "private"},
                    "text": "Hi! How can I help you today?\n\nReply with the number or tell me what you need.",
                },
            },
        }],
    }
    dispatched = []

    async def _fake_dispatch(**kw):
        dispatched.append(kw)

    async def _get(*a, **k):
        ch._running = False
        return MagicMock(json=MagicMock(return_value=batch))

    async def _post(*a, **k):
        return MagicMock(json=MagicMock(return_value={"ok": True}))

    client = MagicMock()
    client.get = _get
    client.post = _post
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = MagicMock()
    pool.set = AsyncMock(return_value=True)
    with patch("httpx.AsyncClient", return_value=cm), patch(
        "aios.core.dispatch.dispatch_inbound", _fake_dispatch
    ), patch("aios.tasks.queue.get_redis_pool", AsyncMock(return_value=pool)):
        ch._running = True
        await asyncio.wait_for(ch._poll_loop("123:ABC"), timeout=5)

    assert dispatched
    assert dispatched[0]["text"] == "I want pricing and a proposal"


def test_plain_chat_text_strips_markdown_and_dedupes_filler():
    from aios.channels.telegram import _plain_chat_text

    src = (
        "Perfect — I'll pull the playbook first.\n\n"
        "Perfect — let me check our knowledge base so I don't guess.\n\n"
        "**Pain:** what problem are you solving right now?\n\n"
        "2. **Budget:** is there a range already approved?"
    )
    out = _plain_chat_text(src)
    assert "**" not in out
    assert out.count("Perfect —") == 1
    assert "Pain:" in out
    assert "Budget:" in out


def test_plain_chat_text_middle_drops_long_replies():
    from aios.channels.telegram import _plain_chat_text

    paras = ["Intro sentence here."] + [
        f"Paragraph number {i} with some detail text to fill space." for i in range(40)
    ] + ["Final question: shall we book Tuesday?"]
    out = _plain_chat_text("\n\n".join(paras))
    assert len(out) <= 1800
    assert out.startswith("Intro sentence")
    assert out.endswith("shall we book Tuesday?")
    assert "…" in out


def test_plain_chat_text_dedupes_repeated_lines():
    """Screenshot regression: same intro sentence emitted twice in one
    paragraph (single newlines, no blank lines between)."""
    from aios.channels.telegram import _plain_chat_text

    src = (
        "Perfeito, vou te apresentar a solução e já te mostro os próximos passos.\n"
        "Perfeito, vou te apresentar a solução e já te mostro os próximos passos.\n"
        "Perfeito, te ajudo a conhecer a solução.\n\n"
        "Para te mostrar o que faz sentido para você, qual é a principal dor que você quer resolver hoje?"
    )
    out = _plain_chat_text(src)
    assert out.count("Perfeito, vou te apresentar") == 1
    assert "Perfeito, te ajudo" not in out
    assert out.endswith("qual é a principal dor que você quer resolver hoje?")


@pytest.mark.asyncio
async def test_telegram_send_chat_action_posts_typing():
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    cm, post, _ = _http({"ok": True, "result": True})
    with patch("httpx.AsyncClient", return_value=cm):
        await ch.send_chat_action("777")
    url = post.await_args[0][0]
    body = post.await_args[1]["json"]
    assert url.endswith("/sendChatAction")
    assert body == {"chat_id": "777", "action": "typing"}


@pytest.mark.asyncio
async def test_telegram_edit_and_delete_message_payloads():
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    cm, post, _ = _http({"ok": True, "result": {"message_id": 55, "text": "old"}})
    with patch("httpx.AsyncClient", return_value=cm):
        assert await ch.edit_message_text("777", "55", "novo texto **negrito**") is True
        assert post.await_args[0][0].endswith("/editMessageText")
        body = post.await_args[1]["json"]
        assert body["chat_id"] == "777" and body["message_id"] == "55"
        assert body["text"] == "novo texto negrito"
    cm2, post2, _ = _http({"ok": True, "result": True})
    with patch("httpx.AsyncClient", return_value=cm2):
        assert await ch.delete_message("777", "55") is True
        assert post2.await_args[0][0].endswith("/deleteMessage")
        assert post2.await_args[1]["json"] == {"chat_id": "777", "message_id": "55"}


@pytest.mark.asyncio
async def test_telegram_poll_never_polls_without_lease(monkeypatch):
    """Redis down must not fall back to unleased polling: a second poller
    (local dev uvicorn) caused permanent 409 wars with prod. Wait instead."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    cm, _post, get = _http({"ok": True, "result": []})

    async def _boom():
        raise ConnectionError("redis down")

    monkeypatch.setattr("aios.tasks.queue.get_redis_pool", _boom)
    ch._running = True
    with patch("httpx.AsyncClient", return_value=cm):
        task = asyncio.create_task(ch._poll_loop("123:ABC"))
        await asyncio.sleep(0.3)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    assert get.await_count == 0


@pytest.mark.asyncio
async def test_telegram_poll_any_first_message_starts_chat():
    """No /start needed: caption-only and photo messages dispatch too
    (previously dropped silently), so the agent can capture intent from
    the very first contact of any kind."""
    ch = TelegramChannel(connection=_Conn(bot_token="123:ABC"))
    batch = {
        "ok": True,
        "result": [
            {
                "update_id": 20,
                "message": {
                    "message_id": 5,
                    "chat": {"id": 777, "type": "private"},
                    "from": {"id": 42, "username": "ana"},
                    "caption": "olha esse erro aqui",
                    "photo": [{"file_id": "x"}],
                },
            },
            {
                "update_id": 21,
                "message": {
                    "message_id": 6,
                    "chat": {"id": 777, "type": "private"},
                    "from": {"id": 42, "username": "ana"},
                    "photo": [{"file_id": "y"}],
                },
            },
        ],
    }
    dispatched = []

    async def _fake_dispatch(**kw):
        dispatched.append(kw)

    cm = _poll_client([batch], on_call=lambda: setattr(ch, "_running", False))
    pool = MagicMock()
    pool.set = AsyncMock(return_value=True)
    pool.delete = AsyncMock()
    pool.eval = AsyncMock(return_value=1)
    with patch("httpx.AsyncClient", return_value=cm), patch(
        "aios.core.dispatch.dispatch_inbound", _fake_dispatch
    ), patch("aios.tasks.queue.get_redis_pool", AsyncMock(return_value=pool)):
        ch._running = True
        await asyncio.wait_for(ch._poll_loop("123:ABC"), timeout=5)

    texts = [d["text"] for d in dispatched]
    assert texts == ["olha esse erro aqui", "[photo sent by customer]"]
