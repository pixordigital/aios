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
    "tudo bem", "como vai você?", "Hola", "hola!", "hola buenas tardes", "hey", "hey there", "heyy",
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

    assert result.startswith("Oi! Que bom ter você aqui.")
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
    assert tokens.startswith("Oi! Que bom ter você aqui.")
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


class _B:
    def __init__(self, i, agent_type, status="archived", name=None, extra_data=None):
        self.id = f"b{i}"
        self.name = name or f"Agent{i}"
        self.agent_type = agent_type
        self.status = status
        self.extra_data = extra_data or {}
        self.system_prompt = "prompt"
        self.org_id = "o"
        self.governance_config = {}


def _sales_pool():
    mgr = _B(0, "manager_sales", name="sales-manager")
    sdr = _B(1, "sdr", name="sales-sdr")
    closer = _B(2, "closer", name="sales-closer")
    team = _Team()
    team.manager_agent_id = mgr.id
    return team, [mgr, sdr, closer]


def test_constructor_strips_archived_unless_multi_opt_in():
    team, pool = _sales_pool()
    live = _B(9, "sdr", status="active", name="Live SDR")
    default = TeamOrchestrator(team, pool + [live])
    assert [a.id for a in default.agents] == [live.id]
    multi = TeamOrchestrator(team, pool + [live], include_archived=True)
    assert {a.id for a in multi.agents} == {a.id for a in pool + [live]}


def test_constructor_excludes_modelless_even_in_multi():
    """Archived = no model assigned (prod rule): modelless members are never
    routable, even when multi opts archived in. Doubles without llm_config
    attr (other tests here) stay eligible by design."""
    team, pool = _sales_pool()
    for a in pool:
        a.llm_config = {"model": "x/y"}
    pool[1].llm_config = {}                      # sdr: archived, no model
    pool[2].llm_config = {"temperature": 0.7}    # closer: config but no model
    multi = TeamOrchestrator(team, pool, include_archived=True)
    assert [a.id for a in multi.agents] == [pool[0].id]


@pytest.mark.asyncio
async def test_intent_pick_skips_modelless_specialist():
    team, pool = _sales_pool()
    support = _B(3, "support", name="support-agent")
    team.manager_agent_id = pool[0].id
    for a in pool + [support]:
        a.llm_config = {"model": "x/y"}
    pool[1].llm_config = {}  # sdr modelless -> out of the pool, not pickable
    orch = TeamOrchestrator(team, pool + [support], include_archived=True)
    assert await orch._intent_pick("Quero conhecer a solução, me manda uma demo") is None
    picked = await orch._intent_pick("Quero fechar o contrato, me passa a proposta com desconto")
    assert picked is not None and picked.name == "sales-closer"


@pytest.mark.asyncio
async def test_intent_pick_deterministic_specialist():
    team, pool = _sales_pool()
    orch = TeamOrchestrator(team, pool, include_archived=True)

    picked = await orch._intent_pick("Quero fechar o contrato, me passa a proposta com desconto")
    assert picked is not None and picked.name == "sales-closer"

    picked = await orch._intent_pick("Quero conhecer a solução, me manda uma demo")
    assert picked is not None and picked.name == "sales-sdr"

    # No intent signal / tie -> fall through to strategy routing.
    assert await orch._intent_pick("olá, tudo bem?") is None
    assert await orch._intent_pick("quero conhecer o preco") is None


@pytest.mark.asyncio
async def test_intent_pick_data_roles():
    mgr = _B(0, "manager", name="data-manager", extra_data={"role": "manager_data"})
    analyst = _B(1, "data_analyst", name="Data Analyst")
    scientist = _B(2, "data_scientist", name="Data Scientist")
    team = _Team()
    team.manager_agent_id = mgr.id
    orch = TeamOrchestrator(team, [mgr, analyst, scientist], include_archived=True)

    picked = await orch._intent_pick("quantos deals abriram ontem?")
    assert picked is not None and picked.name == "Data Analyst"

    picked = await orch._intent_pick("por que a win rate caiu no segmento enterprise?")
    assert picked is not None and picked.name == "Data Scientist"

    # Equal descriptive + investigative signal: ambiguous, no deterministic pick.
    assert await orch._intent_pick("quantos deals abriram e por que caíram?") is None


@pytest.mark.asyncio
async def test_intent_pick_disabled_without_multi_opt_in():
    team, pool = _sales_pool()
    for a in pool:
        a.status = "active"
    orch = TeamOrchestrator(team, pool)  # single-mode construction
    assert await orch._intent_pick("quero fechar o contrato") is None


@pytest.mark.asyncio
async def test_handle_message_multi_intent_routes_without_llm(monkeypatch):
    import aios.core.orchestrator as O

    _patch_side_effects(monkeypatch)
    team, pool = _sales_pool()
    orch = TeamOrchestrator(team, pool, include_archived=True)
    seen = {}

    class _RT:
        async def run(self, conv_id, msg, db=None):
            return "CLOSER-RESPONDEU"

    def _fake_runtime(agent, db=None):
        seen["agent"] = agent.id
        return _RT()

    async def _no_llm(*a, **k):
        raise AssertionError("supervisor LLM consulted despite deterministic intent")

    monkeypatch.setattr(O, "_get_runtime", _fake_runtime)
    monkeypatch.setattr(TeamOrchestrator, "_llm_route", _no_llm)

    result = await orch.handle_message(
        "conv-1", "Quero fechar o contrato, me passa a proposta", _MenuDB()
    )

    assert result == "CLOSER-RESPONDEU"
    assert seen["agent"] == "b2"  # closer, archived but routable in multi


@pytest.mark.asyncio
async def test_handle_message_multi_ambiguous_routes_least_loaded_without_llm(monkeypatch):
    """No intent signal (greeting on a non-frontdesk team): deterministic
    least-loaded specialist in multi, supervisor LLM not consulted."""
    import aios.core.orchestrator as O

    _patch_side_effects(monkeypatch)
    team, pool = _sales_pool()
    orch = TeamOrchestrator(team, pool, include_archived=True)
    seen = {}

    class _RT:
        async def run(self, conv_id, msg, db=None):
            return "SDR-RESPONDEU"

    def _fake_runtime(agent, db=None):
        seen["agent"] = agent.id
        return _RT()

    async def _no_llm(*a, **k):
        raise AssertionError("LLM router consulted despite deterministic fallback")

    monkeypatch.setattr(O, "_get_runtime", _fake_runtime)
    monkeypatch.setattr(TeamOrchestrator, "_llm_route", _no_llm)

    result = await orch.handle_message("conv-1", "olá, tudo bem?", _MenuDB())

    assert result == "SDR-RESPONDEU"
    assert seen["agent"] == "b1"  # sales-sdr: first least-loaded specialist


@pytest.mark.asyncio
async def test_handle_message_multi_hierarchical_ambiguous_skips_llm_chain(monkeypatch):
    """Hierarchical in multi with no intent signal: least-loaded specialist
    directly, orch/manager LLM chain not consulted."""
    import aios.core.orchestrator as O

    _patch_side_effects(monkeypatch)
    mgr = _B(0, "manager", name="data-manager", extra_data={"role": "manager_data"})
    analyst = _B(1, "data_analyst", name="Data Analyst")
    scientist = _B(2, "data_scientist", name="Data Scientist")
    team = _Team()
    team.routing_strategy = "hierarchical"
    team.manager_agent_id = mgr.id
    orch = TeamOrchestrator(team, [mgr, analyst, scientist], include_archived=True)
    seen = {}

    class _RT:
        async def run(self, conv_id, msg, db=None):
            return "ANALYST-RESPONDEU"

    def _fake_runtime(agent, db=None):
        seen["agent"] = agent.id
        return _RT()

    async def _no_chain(*a, **k):
        raise AssertionError("hierarchical LLM chain consulted despite fallback")

    monkeypatch.setattr(O, "_get_runtime", _fake_runtime)
    monkeypatch.setattr(TeamOrchestrator, "_hierarchical_route", _no_chain)

    result = await orch.handle_message("conv-1", "preciso de ajuda com isso", _MenuDB())

    assert result == "ANALYST-RESPONDEU"
    assert seen["agent"] == "b1"
