"""The inbound → agent → reply chain, and the automations that feed it.

Each defect here either lost a customer message, routed it to the wrong
tenant, or produced a green job for work that never happened.
"""

import inspect
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


# ─── delivery: a repeated reply was silently swallowed ─────────────────────

def test_idempotency_key_distinguishes_two_real_sends():
    """The key was sha256(conversation | text | hour). Two inbound messages in
    one hour whose agent reply was byte-identical produced the same key, so the
    pre-check dropped the second — no send, no error, no DLQ."""
    from aios.core.delivery import deliver_message

    src = inspect.getsource(deliver_message)
    assert "msg_id" in src, "the inbound message id is not part of the key"


# ─── DLQ replay could never succeed ───────────────────────────────────────

def test_dlq_replay_passes_args_positionally():
    """write_dlq stores {"args": [...], "kwargs": {...}} but retry did
    `enqueue_job(name, **payload)`, so arq got zero positional args and pushed
    "args"/"kwargs" in as keyword arguments. Every replay died on a TypeError
    while the row had already been marked `retried`."""
    from aios.core.dead_letter import retry_dlq

    src = inspect.getsource(retry_dlq)
    assert "payload.get(\"args\")" in src
    assert "enqueue_job(entry.job_name, **payload)" not in src, (
        "the whole payload dict is still splatted into the job as kwargs"
    )


def test_dlq_replay_marks_recovered_only_after_enqueue():
    from aios.core.dead_letter import retry_dlq

    src = inspect.getsource(retry_dlq)
    enqueue_at = src.index("enqueue_job")
    mark_at = src.index('status = "retried"')
    assert enqueue_at < mark_at, "the row is marked recovered before the job is queued"


# ─── a failed run looked like a successful job ─────────────────────────────

def test_failed_agent_run_retries_and_dead_letters():
    """AgentRuntime never raises, so a run that produced no answer fell through
    to `return`, set inbound_completed, and exited 0 — no retry, no DLQ entry,
    nothing for an operator to see.

    Updated 2026-12-10: screened failures now dead-letter IMMEDIATELY instead
    of raising for wrapper retries — the run already exhausted its own trials,
    so 3 identical re-runs only added minutes of customer silence (prod
    Telegram greeting took 62s x3 attempts before DLQ)."""
    src = (ROOT / "aios/tasks/jobs.py").read_text()
    block = src[src.index("if is_failed_run(reply_text):"):]
    block = block[: block.index("else:")]
    assert "write_dlq" in block, "a failed run still leaves no DLQ trace"
    assert "agent run produced no answer" in block
    assert "raise RuntimeError" not in block, "screened failures must not re-run via wrapper retries"


def test_limit_denial_and_stopped_team_reach_the_dlq():
    src = (ROOT / "aios/tasks/jobs.py").read_text()
    assert "org limit: " in src, "a quota denial is dropped without a DLQ entry"
    assert "every agent in the team is stopped" in src


# ─── channel lifecycle ────────────────────────────────────────────────────

def test_channel_toggle_and_create_start_the_adapter():
    """main.py started channels once during lifespan and nothing else did, so a
    channel created or re-enabled afterwards never opened its poll loop, and a
    disabled one kept polling and replying."""
    from aios.channels.manager import ChannelManager

    assert hasattr(ChannelManager, "sync"), "no way to start/stop an adapter on demand"
    for path in ("aios/api/channels.py", "aios/dashboard/app.py"):
        src = (ROOT / path).read_text()
        assert "_sync_channel" in src, f"{path} toggles the flag without syncing the adapter"


# ─── event triggers were creatable but inert ──────────────────────────────

def test_event_triggers_actually_fire():
    """fire_event_triggers existed with zero call sites, so every "event"
    trigger the dashboard could create was inert."""
    callers = []
    for p in ROOT.glob("aios/**/*.py"):
        if p.name == "automations.py":
            continue
        if "fire_event_triggers(" in p.read_text():
            callers.append(p.name)
    assert callers, "fire_event_triggers has no callers — event triggers never run"


# ─── web channel could not deliver ────────────────────────────────────────

@pytest.mark.asyncio
async def test_web_channel_send_returns_an_id():
    """send() returned None unconditionally and delivery.py treats None as
    "channel unavailable", so every web-chat reply was retried 3x and
    dead-lettered even though the agent had answered."""
    from aios.channels.base import OutboundMessage
    from aios.channels.web import WebChannel

    out = await WebChannel().send(OutboundMessage("c1", "oi", "conn-1"))
    assert out is not None, "still returns None → the reply is dead-lettered"


def test_web_chat_socket_endpoint_exists():
    """Nothing registered into WebChannel._connections and nothing called its
    handle_incoming, so the web channel had no transport at all."""
    assert hasattr(__import__("aios.channels.web", fromlist=["WebChannel"]).WebChannel, "attach")
    src = (ROOT / "aios/api/ws.py").read_text()
    assert '/ws/chat' in src, "no endpoint registers a web-chat socket"


def test_web_messages_carry_a_dedup_key():
    """jobs.py derives its dedup key from extra["msg_id"]; web messages had
    none, so every one looked new and could be answered twice."""
    from aios.channels.web import WebChannel

    src = inspect.getsource(WebChannel.handle_incoming)
    assert "msg_id" in src


# ─── tenant isolation on inbound webhooks ─────────────────────────────────

def test_email_and_voice_webhooks_do_not_pick_an_arbitrary_tenant():
    """Both did `select(ChannelConnection).where(type==..., is_active)
    .scalars().first()` with no org filter and no tenant identity in the
    payload, so with two tenants every inbound mail/call went to whichever row
    came first — wrong agent, wrong budget, wrong org_id."""
    for path in ("aios/api/email_webhook.py", "aios/api/voice_webhook.py"):
        src = (ROOT / path).read_text()
        assert "more than one active" in src, (
            f"{path} still auto-resolves one connection across all tenants"
        )


def test_email_reply_is_addressed_to_the_sender():
    """`to = self._config.get("last_from", "") or email_addr` — last_from is
    written nowhere, so every reply went to the agent's own mailbox and the
    customer never received it."""
    from aios.channels.email_ import EmailChannel

    src = inspect.getsource(EmailChannel.send)
    assert "from_email" in src or 'extra.get("from")' in src
    assert 'or email_addr\n            msg["To"] = to' not in src


# ─── two pollers per mailbox ──────────────────────────────────────────────

def test_only_one_poller_per_mailbox_or_bot_token():
    """gunicorn runs --workers 2 and the lifespan runs per worker, so email and
    Telegram each started two long-pollers against the same account."""
    for path, marker in (
        ("aios/channels/email_.py", "_claim_mailbox"),
        ("aios/channels/telegram.py", "aios:telegram-poll"),
    ):
        assert marker in (ROOT / path).read_text(), f"{path} has no poll lease"


# ─── workflow tool nodes ──────────────────────────────────────────────────

def test_workflow_reads_org_before_building_the_tool_engine():
    """The ToolEngine line read `org` one statement before it was assigned, so
    every tool node in every workflow raised UnboundLocalError."""
    from aios.core.workflow import WorkflowEngine

    src = inspect.getsource(WorkflowEngine)
    org_at = src.index('org = shared.get("org_id")')
    engine_at = src.index("ToolEngine(")
    tool_at = src.index("[node.tool_name]", engine_at)
    assert org_at < engine_at < tool_at


# ─── guard deferrals could loop forever ───────────────────────────────────

def test_guard_deferral_counts_and_eventually_dead_letters():
    """The defer re-enqueued with the same `attempt`, so a guard block that did
    not clear inside 30s retried forever: no DLQ, no signal, no _MAX_RETRIES."""
    from aios.core.delivery import _MAX_DEFERS, deliver_message

    assert _MAX_DEFERS > 0
    src = inspect.getsource(deliver_message)
    assert "attempt + 1" in src, "the defer still passes `attempt` unchanged"


# ─── voice ────────────────────────────────────────────────────────────────

def test_voice_ack_does_not_repeat_the_caller():
    """The bridge synthesised the INBOUND text and returned it, so a caller
    heard themselves back instead of the agent."""
    src = (ROOT / "aios/api/voice.py").read_text()
    ack = src[src.index("synthesize("):]
    ack = ack[: ack.index("return {")]
    assert "text[:500]" not in ack, "the ack still synthesises the caller's words"


def test_voice_stt_is_not_configured_by_default():
    """voice_stt_url defaulted to a host that only exists under an opt-in
    compose profile, so VoiceChannel.test() claimed "+ STT configurado" and
    every transcription failed on DNS."""
    from aios.config import settings

    assert settings.voice_stt_url == "", "STT still points at a service that is not running"


def test_voice_call_meters_a_queued_call():
    """cost was 0.02 only when status == 'dialing', but place_call returns
    'queued' and flips later, so voice minutes were never billed."""
    src = (ROOT / "aios/tools/voice_call.py").read_text()
    assert 'res.get("status") == "dialing"' not in src, (
        "cost still keys off a status the tool never sees"
    )


# ─── inbound email died on a NameError before dispatching ─────────────────

async def test_inbound_email_dispatches_to_the_explicit_channel(
    test_session, test_org, monkeypatch
):
    """_process_inbound_email read `body`, which only exists in its *caller's*
    scope -- the payload parameter is `email_data`. Every inbound email raised
    NameError, so the tenant-selection code directly below it (added to stop
    tenant B's mail being answered by tenant A's agent) had never run once."""
    from contextlib import asynccontextmanager

    from aios.db.models import ChannelConnection

    conn = ChannelConnection(
        channel_type="email",
        label="inbox",
        config={},
        is_active=True,
        org_id=test_org.id,
    )
    test_session.add(conn)
    await test_session.commit()

    @asynccontextmanager
    async def fake_db_session():
        yield test_session

    monkeypatch.setattr("aios.db.backend.db_session", fake_db_session)

    seen: list[dict] = []

    async def fake_dispatch(**kw):
        seen.append(kw)

    monkeypatch.setattr("aios.core.dispatch.dispatch_inbound", fake_dispatch)

    from aios.api.email_webhook import _process_inbound_email

    await _process_inbound_email(
        {"from": "buyer@example.com", "channel_id": str(conn.id)}, "sendgrid"
    )

    assert len(seen) == 1, f"the explicit channel_id did not reach dispatch_inbound (got {seen})"
    assert seen[0]["channel_connection_id"] == str(conn.id)


async def test_inbound_email_refuses_to_guess_between_two_mailboxes(
    test_session, test_org, monkeypatch
):
    """Auto-resolution is only safe while it is unambiguous. Two active email
    connections and no channel_id must be refused, not resolved to whichever
    row the database happened to return first."""
    from contextlib import asynccontextmanager

    from aios.db.models import ChannelConnection

    for label in ("inbox-a", "inbox-b"):
        test_session.add(
            ChannelConnection(
                channel_type="email",
                label=label,
                config={},
                is_active=True,
                org_id=test_org.id,
            )
        )
    await test_session.commit()

    @asynccontextmanager
    async def fake_db_session():
        yield test_session

    monkeypatch.setattr("aios.db.backend.db_session", fake_db_session)

    async def fake_dispatch(**kw):
        raise AssertionError("dispatched an ambiguous inbound email")

    monkeypatch.setattr("aios.core.dispatch.dispatch_inbound", fake_dispatch)

    from aios.api.email_webhook import _process_inbound_email

    out = await _process_inbound_email({"from": "buyer@example.com"}, "sendgrid")

    assert out.get("ok") is False, out


@pytest.mark.asyncio
async def test_run_with_typing_refreshes_and_cancels(monkeypatch):
    """Telegram typing indicator runs during the agent run and stops after."""
    import asyncio as _asyncio
    from types import SimpleNamespace

    from aios.channels.manager import manager as _cmgr
    from aios.tasks.jobs import _run_with_typing

    calls = []

    class _FakeCh:
        async def send_chat_action(self, chat_id):
            calls.append(chat_id)

    builds = []

    def _fake_build(conn, agent_or_team=None, db=None):
        builds.append(conn)
        return _FakeCh()

    monkeypatch.setattr(_cmgr, "build", _fake_build)

    async def _run():
        await _asyncio.sleep(0.05)
        return "ok"

    conn = SimpleNamespace(channel_type="telegram", config={}, id="c1", org_id="o1", label="t", agent_id=None, team_id=None)
    result = await _run_with_typing(_run(), conn, None, None, "777")
    assert result == "ok"
    assert calls == ["777"]
    await _asyncio.sleep(0.1)
    assert calls == ["777"]  # refresher cancelled, no leak

    # Non-telegram channels never build/refresh.
    conn_slack = SimpleNamespace(channel_type="slack", config={}, id="c2", org_id="o1", label="s", agent_id=None, team_id=None)
    builds.clear()
    result = await _run_with_typing(_run(), conn_slack, None, None, "777")
    assert result == "ok" and builds == []


@pytest.mark.asyncio
async def test_dispatch_enqueue_failure_processes_inline(monkeypatch):
    """Redis enqueue failure (DNS/pool blip during deploy churn) must not
    lose the message to DLQ-only: process inline in this process."""
    import asyncio as _asyncio

    import aios.core.dead_letter as dlq_mod
    import aios.tasks.jobs as jobs_mod

    calls = []

    async def _fake_process(ctx, *args, **kw):
        calls.append(args)

    monkeypatch.setattr(jobs_mod, "process_inbound", _fake_process)

    async def _boom_pool():
        raise ConnectionError("redis pool unavailable (retry cooldown)")

    monkeypatch.setattr("aios.tasks.queue.get_redis_pool", _boom_pool)
    dlq_calls = []

    async def _fake_dlq(**kw):
        dlq_calls.append(kw)

    monkeypatch.setattr(dlq_mod, "write_dlq", _fake_dlq)

    from aios.core.dispatch import dispatch_inbound

    await dispatch_inbound(
        "telegram", "conn1", "", "Oi", "42",
        {"chat_id": 777, "msg_id": "telegram:777:1"},
    )
    await _asyncio.sleep(0.2)
    assert calls and calls[0][3] == "Oi"
    assert dlq_calls == []


class _StreamFakeCh:
    def __init__(self):
        self.sends = []
        self.edits = []
        self.deletes = []
        self.typing = []
        self._n = 0

    async def send_chat_action(self, chat_id):
        self.typing.append(chat_id)

    async def send(self, message):
        self._n += 1
        self.sends.append(message.text)
        return f"m{self._n}"

    async def edit_message_text(self, chat_id, message_id, text):
        self.edits.append((message_id, text))
        return True

    async def delete_message(self, chat_id, message_id):
        self.deletes.append(message_id)
        return True


class _StreamFakeAuto:
    def __init__(self, events):
        self._events = events

    def _needs_hitl(self, response, user_message):
        return "8.000" in (response or "")

    async def run_stream(self, conv_id, text, db=None):
        for ev in self._events:
            yield ev

    async def run(self, conv_id, text, db=None):  # buffered path must stay unused
        raise AssertionError("auto.run used instead of run_stream")


def _stream_conn():
    from types import SimpleNamespace

    return SimpleNamespace(channel_type="telegram", config={"bot_token": "x"}, id="c1", org_id="o1", label="t", agent_id="a1", team_id=None)


@pytest.mark.asyncio
async def test_stream_telegram_sends_early_and_final_edits(monkeypatch):
    import aios.tasks.jobs as jobs_mod

    ch = _StreamFakeCh()
    monkeypatch.setattr(jobs_mod, "_telegram_channel_for", lambda conn, a, db: ch)
    full = "Perfeito, posso te ajudar com isso hoje. Primeiro me conta sua maior dor."
    auto = _StreamFakeAuto([
        {"type": "trial_start", "trial": 1},
        {"type": "token", "content": "Perfeito, posso te ajudar com isso hoje."},
        {"type": "token", "content": " Primeiro me conta sua maior dor."},
        {"type": "autonomous_done", "result": full},
    ])
    final, msg_id, _ = await jobs_mod._stream_telegram_reply(
        auto, "conv1", "oi", None, _stream_conn(), None, {"chat_id": 777}
    )
    assert final == full and msg_id == "m1"
    assert len(ch.sends) == 1 and ch.sends[0].startswith("Perfeito")
    assert ch.deletes == []
    assert ch.edits and ch.edits[-1] == ("m1", full)


@pytest.mark.asyncio
async def test_stream_telegram_trial_retry_retracts_and_resets(monkeypatch):
    import aios.tasks.jobs as jobs_mod

    ch = _StreamFakeCh()
    monkeypatch.setattr(jobs_mod, "_telegram_channel_for", lambda conn, a, db: ch)
    good = "Entendi seu cenário. Vamos começar pela dor principal da operação."
    auto = _StreamFakeAuto([
        {"type": "trial_start", "trial": 1},
        {"type": "token", "content": "Rascunho ruim que nao deve ficar visivel ao cliente."},
        {"type": "trial_start", "trial": 2},
        {"type": "token", "content": good},
        {"type": "autonomous_done", "result": good},
    ])
    final, msg_id, _ = await jobs_mod._stream_telegram_reply(
        auto, "conv1", "oi", None, _stream_conn(), None, {"chat_id": 777}
    )
    assert final == good and msg_id == "m2"
    assert ch.deletes == ["m1"]
    assert len(ch.sends) == 2


@pytest.mark.asyncio
async def test_stream_telegram_hitl_gated_draft_retracted(monkeypatch):
    import aios.tasks.jobs as jobs_mod

    ch = _StreamFakeCh()
    monkeypatch.setattr(jobs_mod, "_telegram_channel_for", lambda conn, a, db: ch)
    hitl = "⏸️ [HITL] Ação requer aprovação humana (ID: a1). Valor > R$5000."
    auto = _StreamFakeAuto([
        {"type": "trial_start", "trial": 1},
        {"type": "token", "content": "Perfeito, vou montar sua proposta detalhada agora mesmo."},
        {"type": "token", "content": " Consigo fechar por R$ 8.000."},
        {"type": "autonomous_done", "result": hitl},
    ])
    final, msg_id, _ = await jobs_mod._stream_telegram_reply(
        auto, "conv1", "quero proposta", None, _stream_conn(), None, {"chat_id": 777}
    )
    assert final.startswith("⏸️ [HITL]") and msg_id is None
    assert ch.deletes == ["m1"]  # gated draft retracted, never left visible


@pytest.mark.asyncio
async def test_stream_telegram_price_draft_retracted(monkeypatch):
    import aios.tasks.jobs as jobs_mod

    ch = _StreamFakeCh()
    monkeypatch.setattr(jobs_mod, "_telegram_channel_for", lambda conn, a, db: ch)
    full = "Perfeito, vou verificar sua solicitação agora. O plano custa R$ 300 por mês."
    auto = _StreamFakeAuto([
        {"type": "trial_start", "trial": 1},
        {"type": "token", "content": "Perfeito, vou verificar sua solicitação agora."},
        {"type": "token", "content": " O plano custa R$ 300 por mês."},
        {"type": "autonomous_done", "result": full},
    ])
    final, msg_id, _ = await jobs_mod._stream_telegram_reply(
        auto, "conv1", "oi", None, _stream_conn(), None, {"chat_id": 777}
    )
    # Interim price sentence retracted like a HITL-gated draft; caller gets
    # the guarded final text to deliver buffered (placeholder, no amount).
    assert ch.deletes == ["m1"] and msg_id is None
    assert "300" not in final
    assert "guardrail de saída" in final
