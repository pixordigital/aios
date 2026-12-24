"""Detached autonomous HITL verdict resume — bounded, org-scoped, one-shot.

No DB/LLM here. The handler must resume only on a real approval, keep the org
and conversation, and leave side-effect gating to AgentRuntime.
"""

from contextlib import asynccontextmanager

import pytest

from aios.db.models import PendingAction


@pytest.fixture(autouse=True)
async def _fresh_db():
    """Shadow conftest's autouse drop_all/create_all; these fakes need no DB."""
    yield


class _Agent:
    id = "a-hitl"
    org_id = "org-1"
    name = "Auto"
    system_prompt = "p"
    llm_config = {}
    tools = []
    governance_config = {"autonomous": True, "hitl_enabled": True, "max_trials": 1}
    extra_data: dict = {}


class _Conv:
    def __init__(self, org_id="org-1", extra=None):
        self.id = "conv-1"
        self.org_id = org_id
        self.extra_data = {} if extra is None else extra


class _ApprovalRow:
    def __init__(self, action_id, org_id="org-1", status="approved",
                 decided_by="human-1", tool_name="autonomous_hitl", tool_args=None):
        self.id = action_id
        self.org_id = org_id
        self.status = status
        self.decided_by = decided_by
        self.tool_name = tool_name
        self.tool_args = {} if tool_args is None else tool_args


class _DB:
    def __init__(self, conv, approval=None):
        self.conv = conv
        self.approval = approval
        self.commits = 0

    async def get(self, model, ident, **kwargs):
        if model is PendingAction:
            if self.approval is None or ident != self.approval.id:
                return None
            return self.approval
        assert ident == self.conv.id
        if "with_for_update" in kwargs:
            assert kwargs["with_for_update"] is True
        return self.conv

    async def commit(self):
        self.commits += 1


class _Runtime:
    def __init__(self):
        self.calls = []

    async def run(self, conv_id, message, db=None, approved_hitl=None):
        # No _hitl_tool_reason / tool_engine here on purpose: the handler may
        # not duplicate AgentRuntime's pre-execution gate.
        self.calls.append((conv_id, message, db, approved_hitl))


def _harness(monkeypatch, conv, approval=None):
    from aios.core.autonomous_agent import AutonomousAgent
    from aios.db import backend as db_backend

    auto = AutonomousAgent(_Agent())
    auto.runtime = _Runtime()
    backend_db = _DB(conv, approval)

    @asynccontextmanager
    async def _session():
        yield backend_db

    monkeypatch.setattr(db_backend, "db_session", _session)
    return auto, backend_db


def _verdict(monkeypatch, approved, seen):
    from aios.core.approval import approval_manager

    async def _decide(**kwargs):
        seen.update(kwargs)
        return approved

    monkeypatch.setattr(approval_manager, "request_approval", _decide)


@pytest.mark.asyncio
async def test_approval_resumes_once_in_org_and_conversation(monkeypatch):
    args = {
        "user_message": "do the thing",
        "response": "approval needed",
        "reason": "high value",
    }
    row = _ApprovalRow("act-1", tool_args=args)
    auto, backend_db = _harness(monkeypatch, _Conv(extra={"keep": "yes"}), row)
    seen = {}
    _verdict(monkeypatch, True, seen)
    hitl_calls = []

    async def _no_second_hitl(*a, **kw):
        hitl_calls.append((a, kw))
        return "act-unexpected"

    auto._create_hitl = _no_second_hitl

    await auto._await_hitl_decision(
        "act-1", "conv-1", "do the thing", "approval needed", "high value"
    )

    assert seen["org_id"] == "org-1"
    assert seen["conversation_id"] == "conv-1"
    assert seen["tool_name"] == "autonomous_hitl"
    assert seen["tool_args"] == args
    assert len(auto.runtime.calls) == 1
    conv_id, message, db, marker = auto.runtime.calls[0]
    assert (conv_id, message) == ("conv-1", "do the thing")
    assert db is backend_db
    assert marker == {
        "action_id": "act-1",
        "tool_name": "autonomous_hitl",
        "tool_args": args,
    }
    assert hitl_calls == []  # no chained HITL for the same action
    assert backend_db.commits == 1
    assert backend_db.conv.extra_data == {
        "keep": "yes",
        "autonomous_hitl_resumed": ["act-1"],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("row", [
    None,
    _ApprovalRow("act-5", status="pending"),
    _ApprovalRow("act-5", org_id="org-2"),
    _ApprovalRow("act-5", decided_by=None),
])
async def test_no_valid_approved_row_does_not_resume(monkeypatch, row):
    auto, backend_db = _harness(monkeypatch, _Conv(), row)
    seen = {}
    _verdict(monkeypatch, True, seen)

    await auto._await_hitl_decision(
        "act-5", "conv-1", "do the thing", "approval needed", "high value"
    )

    assert auto.runtime.calls == []
    assert backend_db.commits == 0
    assert "autonomous_hitl_resumed" not in backend_db.conv.extra_data


@pytest.mark.asyncio
async def test_reject_or_timeout_does_not_resume(monkeypatch):
    # request_approval returns False for both reject and timeout.
    auto, backend_db = _harness(monkeypatch, _Conv())
    seen = {}
    _verdict(monkeypatch, False, seen)

    await auto._await_hitl_decision(
        "act-2", "conv-1", "do the thing", "approval needed", "high value"
    )

    assert auto.runtime.calls == []
    assert backend_db.commits == 0
    assert "autonomous_hitl_resumed" not in backend_db.conv.extra_data


@pytest.mark.asyncio
async def test_repeated_verdict_cannot_resume_twice(monkeypatch):
    auto, backend_db = _harness(monkeypatch, _Conv(), _ApprovalRow("act-3"))
    seen = {}
    _verdict(monkeypatch, True, seen)

    for _ in range(2):
        await auto._await_hitl_decision(
            "act-3", "conv-1", "do the thing", "approval needed", "high value"
        )

    assert len(auto.runtime.calls) == 1
    assert backend_db.commits == 1
    assert backend_db.conv.extra_data["autonomous_hitl_resumed"] == ["act-3"]


@pytest.mark.asyncio
async def test_cross_org_conversation_is_not_resumed(monkeypatch):
    auto, backend_db = _harness(monkeypatch, _Conv(org_id="org-2"))
    seen = {}
    _verdict(monkeypatch, True, seen)

    await auto._await_hitl_decision(
        "act-4", "conv-1", "do the thing", "approval needed", "high value"
    )

    assert auto.runtime.calls == []
    assert backend_db.commits == 0
    assert "autonomous_hitl_resumed" not in backend_db.conv.extra_data


class _HitlRuntime:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def run_stream(self, conv_id, message, db=None):
        self.calls.append((conv_id, message, db))
        yield {"type": "token", "content": self.response}


@pytest.mark.asyncio
async def test_non_resumed_run_still_creates_hitl():
    from aios.core.autonomous_agent import AutonomousAgent

    auto = AutonomousAgent(_Agent())
    auto.runtime = _HitlRuntime("Vou criar proposta de R$ 10.000 para o deal")
    hitl_calls = []

    async def _record_hitl(conv_id, user_message, response, db, reason="Valor > threshold"):
        hitl_calls.append((conv_id, user_message, response, db, reason))
        return "act-new"

    auto._create_hitl = _record_hitl

    result = await auto.run("conv-1", "Crie uma proposta de R$ 10.000 para o deal")

    assert result.startswith("⏸️ [HITL]")
    assert "act-new" in result
    assert len(hitl_calls) == 1
    assert hitl_calls[0][0] == "conv-1"
    assert "10.000" in hitl_calls[0][2]


class _EmptyStreamRuntime:
    """Runtime produced a reply (persisted as a Message) but streamed no
    token events to AutonomousAgent — the prod Telegram /start failure."""

    async def run_stream(self, conv_id, message, db=None):
        if False:
            yield {"type": "token", "content": ""}


class _ErrorStreamRuntime:
    async def run_stream(self, conv_id, message, db=None):
        yield {"type": "error", "error": "provider rate limited"}


class _FallbackDB:
    def __init__(self, conv, persisted):
        self.conv = conv
        self.persisted = persisted

    async def get(self, model, ident, **kwargs):
        return self.conv

    async def execute(self, stmt):
        persisted = self.persisted

        class _Scalars:
            def first(self):
                return persisted

        class _Result:
            def scalars(self):
                return _Scalars()

        return _Result()

    async def commit(self):
        pass


@pytest.mark.asyncio
async def test_empty_stream_falls_back_to_persisted_reply(monkeypatch):
    """Empty collected chunks must not escalate to HITL when the runtime
    already persisted a real assistant reply for this trial."""
    from aios.core.autonomous_agent import AutonomousAgent
    from aios.db import backend as db_backend

    greeting = "Oi! Tudo bem? Me diga a tarefa que você quer executar hoje."
    conv = _Conv()
    fake_db = _FallbackDB(conv, greeting)

    @asynccontextmanager
    async def _session():
        yield fake_db

    monkeypatch.setattr(db_backend, "db_session", _session)

    auto = AutonomousAgent(_Agent())
    auto.runtime = _EmptyStreamRuntime()

    # /start is covered by the pure-greeting fast-path test below; this one
    # exercises the persisted-reply fallback on a real task message.
    result = await auto.run("conv-1", "quero um relatório de vendas", fake_db)

    assert result == greeting


@pytest.mark.asyncio
async def test_stream_error_is_preserved_instead_of_reported_as_empty(monkeypatch):
    """Runtime failures must survive the autonomous retry/HITL boundary."""
    from aios.core.autonomous_agent import AutonomousAgent

    auto = AutonomousAgent(_Agent())
    auto.runtime = _ErrorStreamRuntime()

    async def _hitl(*args, **kwargs):
        return "act-stream-error"

    auto._create_hitl = _hitl
    result = await auto.run("conv-1", "Quero preços e uma proposta")

    assert "provider rate limited" in result
    assert "Resposta vazia" not in result


class _ToolThenAnswerRuntime:
    """Two iterations in one trial: narration, a tool call, then the answer."""

    async def run_stream(self, conv_id, message, db=None):
        yield {"type": "token", "content": "Vou checar o CRM. Qual é o seu caso?"}
        yield {"type": "tool_call", "tool_calls": [
            {"id": "c1", "function": {"name": "crm_list_deals", "arguments": "{}"}},
        ]}
        yield {"type": "token", "content": "\nAchei 2 deals abertos: seguimos com eles?"}


@pytest.mark.asyncio
async def test_delivered_answer_drops_text_before_last_tool_call():
    """Pre-tool narration was concatenated into the final reply, so the
    customer received an earlier draft plus the real answer (repeated
    questions in the Telegram screenshot)."""
    from aios.core.autonomous_agent import AutonomousAgent

    auto = AutonomousAgent(_Agent())
    auto.runtime = _ToolThenAnswerRuntime()

    result = await auto.run("conv-1", "busca meus deals", None)

    assert "Vou checar" not in result
    assert result == "Achei 2 deals abertos: seguimos com eles?"


def test_evaluator_only_fails_empty_reply():
    """A short-but-real reply is a success; only an empty one fails."""
    from aios.core.autonomous_agent import Evaluator

    ev = Evaluator()
    assert ev.evaluate([], "Oi! Tudo bem?", None)["success"] is True
    assert ev.evaluate([], "", None)["success"] is False
    assert ev.evaluate([], "   ", None)["success"] is False


@pytest.mark.asyncio
async def test_short_persisted_greeting_succeeds_without_hitl(monkeypatch):
    """Prod screenshot: runtime persisted "Oi! Tudo bem?" (13 chars) but the
    <20-char evaluator/fallback thresholds failed every trial and escalated
    to HITL, leaving trace entries stuck at "pending"."""
    from aios.core.autonomous_agent import AutonomousAgent
    from aios.db import backend as db_backend

    greeting = "Oi! Tudo bem?"
    conv = _Conv()
    fake_db = _FallbackDB(conv, greeting)

    @asynccontextmanager
    async def _session():
        yield fake_db

    monkeypatch.setattr(db_backend, "db_session", _session)

    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("")  # streamed nothing; reply is DB-persisted only
    auto.runtime = runtime
    hitl_calls = []

    async def _record(*a, **kw):
        hitl_calls.append((a, kw))
        return "act-x"

    auto._create_hitl = _record

    # Non-greeting task: /start itself is handled by the fast-path test below.
    result = await auto.run("conv-1", "me mostra o resumo do dia", fake_db)

    assert result == greeting
    assert len(runtime.calls) == 1  # no retry loop
    assert hitl_calls == []
    trace = conv.extra_data["autonomous_trace"]
    assert trace[-1]["success"] is True
    assert trace[-1]["reason"] == "ok"  # never stuck at "pending"


@pytest.mark.asyncio
async def test_pure_greeting_short_circuits_without_llm():
    """Prod 2026-12-10: 'Oi' on Telegram took 62s of tool iterations, hit
    max-iterations trouble text, screened out, retried x3 -> silence+DLQ.
    Pure greetings must answer instantly without touching the runtime."""
    from aios.core.autonomous_agent import AutonomousAgent

    auto = AutonomousAgent(_Agent())
    calls = []

    class _RT:
        async def run_stream(self, conv_id, message, db=None):
            calls.append(message)
            yield {"type": "token", "content": "Claro, posso ajudar com isso agora mesmo, me conta mais."}

    auto.runtime = _RT()

    pt = await auto.run("conv-1", "Oi", None)
    assert pt.startswith("Oi! Que bom ter você aqui.") and "Responda com o número" in pt
    en = await auto.run("conv-1", "hello", None)
    assert en.startswith("Hey!") and "Reply with the number" in en
    assert calls == []

    # Greeting + task is NOT pure: normal trial path runs.
    result = await auto.run("conv-1", "oi, quero saber o preço", None)
    assert result == "Claro, posso ajudar com isso agora mesmo, me conta mais."
    assert len(calls) == 1


def test_detect_reply_language():
    from aios.core.autonomous_agent import _detect_reply_language

    assert _detect_reply_language("quero saber o preço do plano") == "Portuguese"
    assert _detect_reply_language("I need help with my account please") == "English"
    assert _detect_reply_language("quiero el precio de mi cuenta") == "Spanish"
    assert _detect_reply_language("gracias") == "Spanish"
    assert _detect_reply_language("obrigado") == "Portuguese"
    assert _detect_reply_language("2") is None
    assert _detect_reply_language("ok") is None


@pytest.mark.asyncio
async def test_menu_choice_and_language_injected(monkeypatch):
    """After the greeting menu (direct-agent path), a bare '2' must reach
    the runtime with the chosen role + menu language context."""
    from contextlib import asynccontextmanager

    from aios.core.autonomous_agent import AutonomousAgent
    from aios.db import backend as db_backend

    menu = (
        "Olá! 👋 Como posso te ajudar hoje?\n\n"
        "1️⃣ Quero conhecer a solução\n"
        "2️⃣ Já sou cliente e preciso de ajuda (suporte)\n"
        "3️⃣ Quero preços e uma proposta\n"
        "4️⃣ Renovação ou minha conta (pós-venda)\n\n"
        "Responda com o número ou me conte o que você precisa."
    )
    conv = _Conv()
    fake_db = _FallbackDB(conv, menu)

    @asynccontextmanager
    async def _session():
        yield fake_db

    monkeypatch.setattr(db_backend, "db_session", _session)

    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Claro, posso ajudar com isso agora mesmo, me conta mais.")
    auto.runtime = runtime

    result = await auto.run("conv-1", "2", fake_db)

    assert result == "Claro, posso ajudar com isso agora mesmo, me conta mais."
    sent = runtime.calls[0][1]
    assert "[initial menu] The customer chose: existing customer support" in sent
    assert "[Customer language: Portuguese." in sent


@pytest.mark.asyncio
async def test_english_message_gets_language_injection(monkeypatch):
    from aios.core.autonomous_agent import AutonomousAgent

    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Claro, posso ajudar com isso agora mesmo, me conta mais.")
    auto.runtime = runtime

    await auto.run("conv-1", "I need help with my account please", None)

    sent = runtime.calls[0][1]
    assert sent.startswith("[Customer language: English. Always reply in English.]")


@pytest.mark.asyncio
async def test_chat_style_injected_only_on_messaging_channels(monkeypatch):
    """Telegram/WhatsApp replies must be brief; Slack keeps long-form."""
    from contextlib import asynccontextmanager

    from aios.core.autonomous_agent import AutonomousAgent
    from aios.db import backend as db_backend

    for channel, expect in (("telegram", True), ("slack", False)):
        conv = _Conv()
        conv.channel = channel
        fake_db = _FallbackDB(conv, "persisted reply text long enough")

        @asynccontextmanager
        async def _session(_db=fake_db):
            yield _db

        monkeypatch.setattr(db_backend, "db_session", _session)
        auto = AutonomousAgent(_Agent())
        runtime = _HitlRuntime("Claro, posso ajudar com isso agora mesmo, me conta mais.")
        auto.runtime = runtime

        result = await auto.run("conv-1", "quero um relatório de vendas", fake_db)
        assert result == "Claro, posso ajudar com isso agora mesmo, me conta mais."
        sent = runtime.calls[0][1]
        assert ("[Chat style" in sent) is expect, channel


@pytest.mark.asyncio
async def test_greeting_on_slack_skips_menu_fastpath(monkeypatch):
    """Menu fast-path is for chat channels; Slack greetings run normally
    (role isolation: specialists handle Telegram, orchestrator owns Slack)."""
    from contextlib import asynccontextmanager

    from aios.core.autonomous_agent import AutonomousAgent
    from aios.db import backend as db_backend

    conv = _Conv()
    conv.channel = "slack"
    fake_db = _FallbackDB(conv, "persisted reply text long enough")

    @asynccontextmanager
    async def _session():
        yield fake_db

    monkeypatch.setattr(db_backend, "db_session", _session)
    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Claro, posso ajudar com isso agora mesmo, me conta mais.")
    auto.runtime = runtime

    result = await auto.run("conv-1", "oi", fake_db)

    assert result == "Claro, posso ajudar com isso agora mesmo, me conta mais."
    assert len(runtime.calls) == 1


@pytest.mark.asyncio
async def test_menu_choice_loads_role_skill(monkeypatch):
    """Menu choice loads the role skill body into the turn (orchestrator
    stays single-agent; the specialist playbook arrives as a skill)."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from aios.core.autonomous_agent import AutonomousAgent
    from aios.core.skills import skill_store
    from aios.db import backend as db_backend

    menu = (
        "Olá! 👋 Como posso te ajudar hoje?\n\n"
        "1️⃣ Quero conhecer a solução\n"
        "2️⃣ Já sou cliente e preciso de ajuda (suporte)\n"
        "3️⃣ Quero preços e uma proposta\n"
        "4️⃣ Renovação ou minha conta (pós-venda)\n\n"
        "Responda com o número ou me conte o que você precisa."
    )
    conv = _Conv()
    fake_db = _FallbackDB(conv, menu)

    @asynccontextmanager
    async def _session():
        yield fake_db

    monkeypatch.setattr(db_backend, "db_session", _session)
    usage = []

    async def _fake_list(agent_id="", org_id="", limit=50, **kw):
        return [SimpleNamespace(id="sk1", name="role:support", content="SKILL-BODY-SUPPORT bob")]

    async def _fake_inc(skill_id, org_id=""):
        usage.append(skill_id)

    monkeypatch.setattr(skill_store, "list", _fake_list)
    monkeypatch.setattr(skill_store, "increment_usage", _fake_inc)

    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Claro, posso ajudar com isso agora mesmo, me conta mais.")
    auto.runtime = runtime

    result = await auto.run("conv-1", "2", fake_db)

    sent = runtime.calls[0][1]
    assert "[SKILL: support]" in sent and "SKILL-BODY-SUPPORT" in sent
    assert usage == ["sk1"]
    assert result.startswith("Claro")


def test_needs_hitl_ignores_customer_side_money():
    """Budget stated by the CUSTOMER is not an agent quote: only money in
    the agent's own response escalates. (2026-12-11: injected skill text
    mentioning R$5k/deal/proposta false-triggered HITL on first menu tap.)"""
    from aios.core.autonomous_agent import AutonomousAgent

    auto = AutonomousAgent(_Agent())
    assert auto._needs_hitl("Entendi, me conta sua dor principal.", "meu budget é R$ 10.000 para proposta") is False
    assert auto._needs_hitl("Posso te fazer por R$ 8.000, proposta fechada.", "ok") is True
    assert auto._needs_hitl("Não posso dar esse desconto.", "quero 15% de desconto") is False
    assert auto._needs_hitl("Consigo 15% de desconto nessa proposta.", "ok") is True


@pytest.mark.asyncio
async def test_menu_choice_skill_text_does_not_false_trigger_hitl(monkeypatch):
    """Skill body mentions R$5k/deal/proposta thresholds — with clean agent
    reply + clean original message, no HITL escalation may fire."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from aios.core.autonomous_agent import AutonomousAgent
    from aios.core.skills import skill_store
    from aios.db import backend as db_backend

    menu = (
        "Olá! 👋 Como posso te ajudar hoje?\n\n"
        "1️⃣ Quero conhecer a solução\n"
        "Responda com o número ou me conte o que você precisa."
    )
    conv = _Conv()
    fake_db = _FallbackDB(conv, menu)

    @asynccontextmanager
    async def _session():
        yield fake_db

    monkeypatch.setattr(db_backend, "db_session", _session)

    async def _fake_list(agent_id="", org_id="", limit=50, **kw):
        return [SimpleNamespace(
            id="sk1", name="role:sdr",
            content="MEDDIC-light only if lead_score>=60 and deal>5k or enterprise; proposta deal R$5k",
        )]

    async def _fake_inc(skill_id, org_id=""):
        return None

    monkeypatch.setattr(skill_store, "list", _fake_list)
    monkeypatch.setattr(skill_store, "increment_usage", _fake_inc)

    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Perfeito, posso te apresentar a solução. Qual é a principal dor que você quer resolver hoje?")
    auto.runtime = runtime
    hitl_calls = []

    async def _record(*a, **kw):
        hitl_calls.append((a, kw))
        return "act-x"

    auto._create_hitl = _record

    result = await auto.run("conv-1", "1", fake_db)

    assert result.startswith("Perfeito, posso te apresentar")
    assert hitl_calls == []


@pytest.mark.asyncio
async def test_menu_choice_sdr_injects_name_first(monkeypatch):
    """Option 1 (sales) opens by the customer's first name when the channel
    provided one (owner ask 2026-12-11). Name rides Message.extra_data."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from aios.core.autonomous_agent import AutonomousAgent
    from aios.core.skills import skill_store
    from aios.db import backend as db_backend

    menu = (
        "Olá! 👋 Como posso te ajudar hoje?\n\n"
        "1️⃣ Quero conhecer a solução\n"
        "Responda com o número ou me conte o que você precisa."
    )

    class _NameDB(_FallbackDB):
        async def execute(self, stmt):
            persisted = self.persisted
            if "extra_data" in str(stmt):
                persisted = {"from_name": "Ana"}

            class _Scalars:
                def first(self):
                    return persisted

            class _Result:
                def scalars(self):
                    return _Scalars()

            return _Result()

    conv = _Conv()
    fake_db = _NameDB(conv, menu)

    @asynccontextmanager
    async def _session():
        yield fake_db

    monkeypatch.setattr(db_backend, "db_session", _session)

    async def _fake_list(agent_id="", org_id="", limit=50, **kw):
        return [SimpleNamespace(id="sk1", name="role:sdr", content="SDR playbook body")]

    async def _fake_inc(skill_id, org_id=""):
        return None

    monkeypatch.setattr(skill_store, "list", _fake_list)
    monkeypatch.setattr(skill_store, "increment_usage", _fake_inc)

    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Ana, perfeito — qual é sua principal dor hoje?")
    auto.runtime = runtime

    result = await auto.run("conv-1", "1", fake_db)

    assert result.startswith("Ana,")
    augmented = runtime.calls[0][1]
    assert "first name (Ana)" in augmented
    assert "[SKILL: sdr]" in augmented


@pytest.mark.asyncio
async def test_hola_returns_canonical_spanish_menu():
    """Plain 'Hola' missed the ES fast-path (only 'buenos dias...' matched),
    so the LLM improvised a differently-formatted menu (prod 2026-12-11
    13:06Z: plain numbers, short labels, no buttons). ES must return the
    canonical template, format-identical to PT/EN."""
    from aios.core.autonomous_agent import (
        _GREETING_MENU_ES,
        _GREETING_MENU_PT,
        AutonomousAgent,
    )

    conv = _Conv()
    conv.channel = "telegram"
    fake_db = _FallbackDB(conv, "")
    auto = AutonomousAgent(_Agent())
    auto.runtime = _HitlRuntime("LLM MUST NOT RUN")

    result = await auto.run("conv-1", "Hola", fake_db)

    assert result == _GREETING_MENU_ES
    assert auto.runtime.calls == []
    es_lines = result.splitlines()
    pt_lines = _GREETING_MENU_PT.splitlines()
    assert len(es_lines) == len(pt_lines)
    assert [bool(line) for line in es_lines] == [bool(line) for line in pt_lines]
    for i in range(1, 5):
        assert f"{i}\ufe0f\u20e3" in es_lines[1 + i]


@pytest.mark.asyncio
async def test_first_message_any_text_captures_intent():
    """No /start prerequisite: a non-greeting first message (no menu shown
    yet, no prior assistant turn) goes straight to intent handling; a
    greeting+task message does the same instead of bouncing off the menu."""
    from aios.core.autonomous_agent import AutonomousAgent

    conv = _Conv()
    conv.channel = "telegram"
    fake_db = _FallbackDB(conv, "")
    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Consigo te passar os preços — qual é sua principal dor hoje?")
    auto.runtime = runtime

    result = await auto.run("conv-1", "Quero preços e uma proposta", fake_db)
    assert result.startswith("Consigo te passar os preços")
    assert runtime.calls, "intent run never reached the runtime"
    assert "Quero preços e uma proposta" in runtime.calls[0][1]

    runtime2 = _HitlRuntime("Consigo te passar os preços — qual é sua principal dor hoje?")
    auto.runtime = runtime2
    result2 = await auto.run("conv-1", "oi, quero preços", fake_db)
    assert result2.startswith("Consigo te passar os preços")
    assert runtime2.calls, "greeting+task first message must capture intent, not menu"


def test_telegram_greeting_openings_match_homepage_assistant():
    """Telegram greetings carry the homepage assistant's welcome voice
    (owner ask 2026-12-11, human-writing style); footers stay byte-identical
    because menu-choice/button language detection keys off them."""
    from aios.api.public_chat import _WELCOME_BY_LANG
    from aios.core.autonomous_agent import (
        _GREETING_MENU_EN,
        _GREETING_MENU_ES,
        _GREETING_MENU_PT,
    )

    assert _GREETING_MENU_PT.startswith(_WELCOME_BY_LANG["pt"])
    assert _GREETING_MENU_EN.startswith(_WELCOME_BY_LANG["en"])
    assert _GREETING_MENU_ES.startswith(_WELCOME_BY_LANG["es"])
    assert _GREETING_MENU_PT.endswith("Responda com o número ou me conte o que você precisa.")
    assert _GREETING_MENU_EN.endswith("Reply with the number or tell me what you need.")
    assert _GREETING_MENU_ES.endswith("Responde con el número o dime qué necesitas.")


@pytest.mark.asyncio
async def test_hey_returns_canonical_english_menu():
    """'Hey' (and variants) are first-class EN greetings: canonical EN menu
    with the Hey opening, LLM not called (owner ask 2026-12-13)."""
    from aios.core.autonomous_agent import _GREETING_MENU_EN, AutonomousAgent

    conv = _Conv()
    conv.channel = "telegram"
    fake_db = _FallbackDB(conv, "")
    auto = AutonomousAgent(_Agent())
    auto.runtime = _HitlRuntime("LLM MUST NOT RUN")

    result = await auto.run("conv-1", "Hey", fake_db)

    assert result == _GREETING_MENU_EN
    assert result.startswith("Hey! Good to have you here.")
    assert auto.runtime.calls == []


def test_detect_reply_language_mes_que_vem_is_portuguese():
    """Prod bug 2026-12-14: PT timeline answer 'mês que vem' scored Spanish
    via lone ambiguous 'que' and flipped the reply language mid-flow."""
    from aios.core.autonomous_agent import _detect_reply_language

    assert _detect_reply_language("mês que vem") == "Portuguese"
    assert _detect_reply_language("no mês que vem") == "Portuguese"
    assert _detect_reply_language("el mes que viene") == "Spanish"
    assert _detect_reply_language("la semana que viene") == "Spanish"
    assert _detect_reply_language("next month") == "English" or _detect_reply_language("next month") is None


class _LangDB(_FallbackDB):
    """Fake DB whose scalars().all() returns per-role contents (newest first)."""

    def __init__(self, conv, user_contents, assistant_contents=()):
        super().__init__(conv, "")
        self._user = list(user_contents)
        self._assistant = list(assistant_contents)

    async def execute(self, stmt):
        params = list(stmt.compile().params.values())
        user_contents, assistant_contents = self._user, self._assistant

        class _Scalars:
            def first(self):
                return ""

            def all(self):
                if "user" in params:
                    return user_contents
                if "assistant" in params:
                    return assistant_contents
                return []

        class _Result:
            def scalars(self):
                return _Scalars()

        return _Result()


@pytest.mark.asyncio
async def test_weak_message_keeps_conversation_language():
    """Ambiguous short turn ('que tal') must not flip a PT conversation to
    Spanish: established conversation language wins over a weak guess."""
    from aios.core.autonomous_agent import AutonomousAgent

    conv = _Conv()
    conv.channel = "telegram"
    fake_db = _LangDB(
        conv,
        user_contents=["que tal", "quero saber o preço do plano"],
        assistant_contents=["Perfeito, posso te ajudar com os preços do plano hoje."],
    )
    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Boa, me conta sua principal dor hoje?")
    auto.runtime = runtime

    await auto.run("conv-1", "que tal", fake_db)

    assert "[Customer language: Portuguese" in runtime.calls[0][1]


@pytest.mark.asyncio
async def test_sdr_skill_stays_injected_during_qualification(monkeypatch):
    """Timeline answer turns later in the flow (no menu this turn) must
    still carry the SDR methodology skill so BANT/lead_score criteria hold."""
    from types import SimpleNamespace

    from aios.core.autonomous_agent import AutonomousAgent
    from aios.core.skills import skill_store

    conv = _Conv()
    conv.channel = "telegram"
    fake_db = _LangDB(
        conv,
        user_contents=["mês que vem", "Quero conhecer a solução"],
        assistant_contents=["Qual seu prazo ideal para começar?"],
    )

    async def _fake_list(agent_id="", org_id="", limit=50, **kw):
        return [SimpleNamespace(id="sk1", name="role:sdr", content="SDR critéria: lead_score>=60 vira SQL")]

    monkeypatch.setattr(skill_store, "list", _fake_list)

    auto = AutonomousAgent(_Agent())
    runtime = _HitlRuntime("Combinado, anoto o prazo e sigo: quem mais usa a ferramenta?")
    auto.runtime = runtime

    result = await auto.run("conv-1", "mês que vem", fake_db)

    augmented = runtime.calls[0][1]
    assert "[SKILL: sdr]" in augmented
    assert "lead_score>=60" in augmented
    assert "[Customer language: Portuguese" in augmented
    assert result.startswith("Combinado")
