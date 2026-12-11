"""Orchestrator regressions: routing that silently reached the wrong agent.

These assert on what `_llm_route` is shown and what it returns, not on the
whole routing path: the route body opens a DB session for the blackboard and
telemetry, which is not what these defects are about.
"""

import hashlib

import pytest

from aios.core.orchestrator import TeamOrchestrator, _json_from_text


class _A:
    def __init__(self, i):
        self.id = f"a{i}"
        self.name = f"Agent{i}"
        self.agent_type = "custom"
        self.system_prompt = f"prompt {i}"
        self.org_id = "o"
        self.governance_config = {}


class _Team:
    routing_strategy = "supervisor"
    orchestrator_agent_id = None
    manager_agent_id = None


def _shard(conv_id: str, n: int) -> list:
    """Mirror of the >=8-agent shard selection in _supervisor_route."""
    h = int(hashlib.md5(conv_id.encode()).hexdigest(), 16) % 4
    return [a for i, a in enumerate([_A(i) for i in range(n)]) if i % 4 == h]


# ─── supervisor sharding remapped the LLM's choice onto the wrong agent ────

@pytest.mark.asyncio
async def test_llm_route_enumerates_the_pool_it_was_given(monkeypatch):
    """The index _llm_route returns indexes whatever list it enumerated. A
    sharded caller used to enumerate the full team and apply the index to the
    shard, remapping the supervisor's pick onto a different agent."""
    team = [_A(i) for i in range(8)]
    orch = TeamOrchestrator(_Team(), team)
    shard = [a for i, a in enumerate(team) if i % 4 == 1]

    shown = {}

    async def _fake_chat(messages, **kw):
        system = messages[0]["content"]
        shown["lines"] = [ln for ln in system.splitlines() if ln.startswith("[")]
        return {"tool_calls": [{"function": {"name": "_route",
                        "arguments": '{"agent_index": 1, "reason": "r", "handoff_message": "m"}'}}]}

    import aios.core.orchestrator as O

    class _P:
        def chat_retry(self, messages, **kw):
            return _fake_chat(messages, **kw)

    monkeypatch.setattr(O, "get_provider", lambda *a, **k: _P())

    async def _shared(_c):
        return ""

    monkeypatch.setattr(orch, "_shared_context_for", _shared)

    routed = await orch._llm_route("msg", "conv", candidates=shard)

    assert routed["agent_index"] == 1
    assert len(shown["lines"]) == len(shard), (
        f"route saw {len(shown['lines'])} candidates, expected the {len(shard)}-member shard"
    )
    # index 1 of the shown list is the agent the caller will actually use
    assert shard[1].name in shown["lines"][1]


@pytest.mark.asyncio
async def test_llm_route_defaults_to_the_whole_team(monkeypatch):
    team = [_A(i) for i in range(3)]
    orch = TeamOrchestrator(_Team(), team)
    shown = {}

    async def _fake_chat(messages, **kw):
        shown["lines"] = [ln for ln in messages[0]["content"].splitlines() if ln.startswith("[")]
        return {"tool_calls": [{"function": {"name": "_route",
                        "arguments": '{"agent_index": 2, "reason": "r", "handoff_message": "m"}'}}]}

    import aios.core.orchestrator as O

    class _P:
        def chat_retry(self, messages, **kw):
            return _fake_chat(messages, **kw)

    monkeypatch.setattr(O, "get_provider", lambda *a, **k: _P())
    monkeypatch.setattr(orch, "_shared_context_for", lambda c: _empty())

    routed = await orch._llm_route("msg", "conv")
    assert routed["agent_index"] == 2 and len(shown["lines"]) == 3


async def _empty():
    return ""


# ─── manager JSON wrapped in prose discarded the whole plan ────────────────

def test_json_from_text_handles_prose_and_fences():
    assert _json_from_text('{"assignments": [{"agent_id": "a1"}]}')["assignments"]
    fenced = 'Aqui está o plano:\n```json\n{"assignments": [{"agent_id": "a2"}]}\n```\nFim.'
    assert _json_from_text(fenced)["assignments"][0]["agent_id"] == "a2"
    inline = 'Plan approved. {"assignments": []} - that is my decision.'
    assert _json_from_text(inline) == {"assignments": []}


def test_json_from_text_returns_none_when_there_is_no_json():
    assert _json_from_text("no json here at all") is None
    assert _json_from_text("") is None


# ─── streaming broadcast skipped the judge ────────────────────────────────

@pytest.mark.asyncio
async def test_broadcast_stream_uses_the_same_judge(monkeypatch):
    """Streaming returned max(len) while non-streaming ran the judge, so the
    same team answered differently depending on the caller's path."""
    orch = TeamOrchestrator(_Team(), [_A(i) for i in range(3)])

    async def _fake_pick(valid):
        return "JUDGED"

    monkeypatch.setattr(orch, "_pick_best_answer", _fake_pick)

    class _RT:
        async def run(self, conv_id, msg, db=None):
            return "  short  "

    monkeypatch.setattr("aios.core.orchestrator._get_runtime", lambda a, db=None: _RT())

    out = []
    async for ev in orch._broadcast_stream("c", "m"):
        if ev["type"] == "token":
            out.append(ev["content"])
    assert "JUDGED" in "".join(out), "streaming broadcast did not run the judge"

# ─── front-desk greeting menu: pure greeting -> manager menu -> direct route ───

from aios.core.orchestrator import _is_greeting_only


@pytest.mark.parametrize("text", [
    "Oi", "Olá!", "oi tudo bem?", "bom dia", "Boa tarde, tudo bem?",
    "good morning", "Good night!", "hello there", "e aí?", "/start",
    "tudo bem", "como vai você?", "Hola", "hola!", "hola buenas tardes",
])
def test_pure_greetings_detected(text):
    assert _is_greeting_only(text) is True


@pytest.mark.parametrize("text", [
    "Oi, quero saber o preço",
    "hello, I need help with my account",
    "bom dia, meu sistema não funciona",
    "quero uma proposta",
    "oito reais pelo plano",
    "",
])
def test_greeting_plus_task_is_not_pure(text):
    assert _is_greeting_only(text) is False


class _FA:
    def __init__(self, aid, typ, name):
        self.id = aid
        self.agent_type = typ
        self.name = name
        self.system_prompt = f"prompt {aid}"
        self.org_id = "o1"
        self.governance_config = {}


class _FDTeam:
    routing_strategy = "supervisor"
    orchestrator_agent_id = "mgr-1"
    manager_agent_id = "mgr-1"
    org_id = "o1"


def _frontdesk():
    return [
        _FA("sdr-1", "sdr", "sales-sdr"),
        _FA("sup-1", "support", "Support"),
        _FA("clo-1", "closer", "sales-closer"),
        _FA("cs-1", "custom", "Customer Success"),
    ]


class _MenuDB:
    def __init__(self, last=""):
        self.last = last
        self.added = []
        self.commits = 0

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1

    async def execute(self, stmt):
        last = self.last

        class _Scalars:
            def first(self):
                return last

        class _Result:
            def scalars(self):
                return _Scalars()

        return _Result()


def _patch_side_effects(monkeypatch):
    import aios.core.orchestrator as O

    monkeypatch.setattr(O.scheduler, "enqueue", lambda *a, **k: None)

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(O, "_maybe_reflect", _noop)


@pytest.mark.asyncio
async def test_greeting_returns_manager_menu_without_llm(monkeypatch):
    import aios.core.orchestrator as O

    _patch_side_effects(monkeypatch)
    orch = TeamOrchestrator(_FDTeam(), _frontdesk())
    db = _MenuDB()
    called = []
    monkeypatch.setattr(O, "_get_runtime", lambda a, db=None: called.append(a) or None)

    result = await orch.handle_message("conv-1", "Bom dia!", db)

    assert result.startswith("Olá!")
    assert "Responda com o número" in result
    assert called == []  # deterministic menu: no agent/LLM run
    assert len(db.added) == 1
    assert db.added[0].agent_id == "mgr-1"  # attributed to the manager
    assert db.added[0].content == result


@pytest.mark.asyncio
async def test_menu_choice_number_routes_directly(monkeypatch):
    import aios.core.orchestrator as O

    _patch_side_effects(monkeypatch)
    orch = TeamOrchestrator(_FDTeam(), _frontdesk())
    menu = orch._frontdesk_menu(orch._frontdesk_options())
    db = _MenuDB(last=menu)
    seen = {}

    class _RT:
        async def run(self, conv_id, msg, db=None):
            seen["msg"] = msg
            return "SUPORTE-RESPONDEU"

    def _fake_runtime(agent, db=None):
        seen["agent"] = agent.id
        return _RT()

    monkeypatch.setattr(O, "_get_runtime", _fake_runtime)

    result = await orch.handle_message("conv-1", "2", db)

    assert seen["agent"] == "sup-1"
    assert "escolheu" in seen["msg"]
    assert result == "SUPORTE-RESPONDEU"


@pytest.mark.asyncio
async def test_menu_choice_keyword_routes_by_intent(monkeypatch):
    import aios.core.orchestrator as O

    _patch_side_effects(monkeypatch)
    orch = TeamOrchestrator(_FDTeam(), _frontdesk())
    opts = orch._frontdesk_options()
    assert orch._menu_choice_agent("quero preços e proposta", opts).id == "clo-1"
    assert orch._menu_choice_agent("renovação da minha conta", opts).id == "cs-1"
    assert orch._menu_choice_agent("quero conhecer a solução", opts).id == "sdr-1"
    assert orch._menu_choice_agent("minha entrega está com problema", opts).id == "sup-1"
    assert orch._menu_choice_agent("texto livre sem palavra do menu", opts) is None


@pytest.mark.asyncio
async def test_greeting_plus_task_falls_through_to_supervisor(monkeypatch):
    _patch_side_effects(monkeypatch)
    orch = TeamOrchestrator(_FDTeam(), _frontdesk())

    async def _fake_route(conv_id, msg, db):
        return "ROUTED"

    monkeypatch.setattr(orch, "_supervisor_route", _fake_route)

    result = await orch.handle_message("conv-1", "oi, quero saber o preço", _MenuDB())

    assert result == "ROUTED"


@pytest.mark.asyncio
async def test_stream_greeting_yields_menu_without_llm_route(monkeypatch):
    orch = TeamOrchestrator(_FDTeam(), _frontdesk())
    db = _MenuDB()

    async def _boom(*a, **k):
        raise AssertionError("llm route must not run for pure greeting")

    monkeypatch.setattr(orch, "_llm_route", _boom)

    events = [ev async for ev in orch._supervisor_route_stream("conv-1", "oi", db)]
    tokens = "".join(ev["content"] for ev in events if ev["type"] == "token")
    assert tokens.startswith("Olá!")
    assert "Responda com o número" in tokens
    assert events[-1]["type"] == "done"
    assert len(db.added) == 1 and db.added[0].agent_id == "mgr-1"


@pytest.mark.asyncio
async def test_stream_menu_choice_yields_specialist_reply(monkeypatch):
    import aios.core.orchestrator as O

    orch = TeamOrchestrator(_FDTeam(), _frontdesk())
    menu = orch._frontdesk_menu(orch._frontdesk_options())
    db = _MenuDB(last=menu)
    seen = {}

    class _RT:
        async def run(self, conv_id, msg, db=None):
            seen["agent_msg"] = msg
            return "SUPORTE-RESPONDEU"

    def _fake_runtime(agent, db=None):
        seen["agent"] = agent.id
        return _RT()

    monkeypatch.setattr(O, "_get_runtime", _fake_runtime)

    events = [ev async for ev in orch._supervisor_route_stream("conv-1", "2", db)]
    tokens = "".join(ev["content"] for ev in events if ev["type"] == "token")

    assert seen["agent"] == "sup-1"
    assert tokens == "SUPORTE-RESPONDEU"
    assert events[-1]["type"] == "done"
