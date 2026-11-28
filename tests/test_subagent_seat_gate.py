"""Subagent spawn must not bypass the per-user/per-model seat gate."""
import json
from types import SimpleNamespace

import pytest

from aios.core.subagent import SubAgentPool, SubagentSpawnError


class _Result:
    def __init__(self, allowed_models=None):
        self._allowed_models = allowed_models

    def scalar_one_or_none(self):
        return self._allowed_models

    def scalars(self):
        return SimpleNamespace(all=lambda: [self._allowed_models] if self._allowed_models else [])


class _SeatDB:
    def __init__(self, extra_data, allowed_models=None):
        self.extra_data = extra_data
        self.allowed_models = allowed_models

    async def get(self, model, ident):
        if model.__name__ == "Organization":
            return SimpleNamespace(
                extra_data=self.extra_data, is_active=True, license_status="active"
            )
        return None

    async def execute(self, stmt, *args, **kwargs):
        if "organization_memberships" in str(stmt):
            return _Result(self.allowed_models)
        return _Result()


class _SessionCtx:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _install_fake_process(monkeypatch):
    import aios.core.subagent as subagent

    class _Proc:
        def start(self):
            pass

        def join(self, timeout=None):
            pass

        def is_alive(self):
            return False

        def terminate(self):
            pass

    class _Queue:
        def empty(self):
            return False

        def get_nowait(self):
            return json.dumps({"status": "completed", "output": "ok"})

    monkeypatch.setattr(subagent.multiprocessing, "Queue", lambda: _Queue())
    monkeypatch.setattr(
        subagent.multiprocessing, "get_context",
        lambda name: SimpleNamespace(Process=lambda **kwargs: _Proc()),
    )


def _patch_db(monkeypatch, db):
    monkeypatch.setattr("aios.db.backend.db_session", lambda: _SessionCtx(db))
    monkeypatch.setenv("AIOS_SUBAGENT_SPAWN_ENABLED", "1")


def _config(model):
    return {"id": "a1", "org_id": "org1", "llm_config": {"model": model}}


@pytest.mark.asyncio
async def test_subagent_denies_user_model_not_in_seats(monkeypatch):
    db = _SeatDB({"unlimited": True, "seats": {"u1": ["openai/gpt-4o-mini"]}})
    _patch_db(monkeypatch, db)

    with pytest.raises(SubagentSpawnError, match="not allowed for model"):
        await SubAgentPool().spawn(_config("openai/gpt-4o"), "work", user_id="u1")


@pytest.mark.asyncio
async def test_subagent_allows_user_model_in_seats(monkeypatch):
    db = _SeatDB({"unlimited": True, "seats": {"u1": ["openai/gpt-4o-mini"]}})
    _patch_db(monkeypatch, db)
    _install_fake_process(monkeypatch)

    result = await SubAgentPool().spawn(_config("openai/gpt-4o-mini"), "work", user_id="u1")

    assert result.status == "completed"
    assert result.output == "ok"


@pytest.mark.asyncio
async def test_subagent_missing_identity_denied_for_seat_gated_org(monkeypatch):
    db = _SeatDB({"unlimited": True, "seats": {"u1": ["openai/gpt-4o-mini"]}})
    _patch_db(monkeypatch, db)

    with pytest.raises(SubagentSpawnError, match="seat identity unavailable"):
        await SubAgentPool().spawn(_config("openai/gpt-4o-mini"), "work")


@pytest.mark.asyncio
async def test_subagent_missing_identity_allowed_for_legacy_org(monkeypatch):
    db = _SeatDB({"unlimited": True})
    _patch_db(monkeypatch, db)
    _install_fake_process(monkeypatch)

    result = await SubAgentPool().spawn(_config("openai/gpt-4o-mini"), "work")

    assert result.status == "completed"


@pytest.mark.asyncio
async def test_api_spawn_threads_authenticated_user_and_model(monkeypatch):
    import aios.api.agents as agents_api
    import aios.core.subagent as subagent

    agent = SimpleNamespace(
        id="a1", name="a", llm_config={"model": "openai/gpt-4o-mini"},
        system_prompt="", tools=[], governance_config={}, org_id="org1",
    )
    calls = {}

    async def _agent(*args, **kwargs):
        return agent

    async def _spawn(**kwargs):
        calls.update(kwargs)
        return SimpleNamespace(
            task_id="t1", status="completed", output="ok", error="", duration_ms=1,
        )

    monkeypatch.setattr(agents_api, "_get_agent_or_404", _agent)
    monkeypatch.setattr(subagent.subagent_pool, "spawn", _spawn)

    res = await agents_api.spawn_subagent(
        "a1", {"prompt": "work"}, db=None, org_id="org1", user=SimpleNamespace(id="u1"),
    )

    assert res["status"] == "completed"
    assert calls["user_id"] == "u1"
    assert calls["model"] == "openai/gpt-4o-mini"


@pytest.mark.asyncio
async def test_runtime_spawn_passes_model_without_inventing_user(monkeypatch):
    from aios.core.agent import AgentRuntime
    import aios.core.subagent as subagent

    agent = SimpleNamespace(
        id="a1", name="a", llm_config={"model": "openai/gpt-4o-mini"},
        system_prompt="", tools=[], governance_config={}, org_id="org1",
    )
    runtime = SimpleNamespace(
        agent=agent, tool_engine=SimpleNamespace(actor_user_id=""),
    )
    calls = {}

    async def _spawn(**kwargs):
        calls.update(kwargs)
        return SimpleNamespace(status="completed", output="ok", error="")

    monkeypatch.setattr(subagent.subagent_pool, "spawn", _spawn)

    assert await AgentRuntime._spawn_subagent(runtime, "work") == "ok"
    assert calls["user_id"] is None
    assert calls["model"] == "openai/gpt-4o-mini"

    await AgentRuntime._spawn_subagent(runtime, "work", user_id="u2")
    assert calls["user_id"] == "u2"


@pytest.mark.asyncio
async def test_runtime_spawn_uses_actor_user_id(monkeypatch):
    from aios.core.agent import AgentRuntime
    import aios.core.subagent as subagent

    agent = SimpleNamespace(
        id="a1", name="a", llm_config={"model": "openai/gpt-4o-mini"},
        system_prompt="", tools=[], governance_config={}, org_id="org1",
    )
    runtime = SimpleNamespace(
        agent=agent, tool_engine=SimpleNamespace(actor_user_id="u1"),
    )
    calls = {}

    async def _spawn(**kwargs):
        calls.update(kwargs)
        return SimpleNamespace(status="completed", output="ok", error="")

    monkeypatch.setattr(subagent.subagent_pool, "spawn", _spawn)

    assert await AgentRuntime._spawn_subagent(runtime, "work") == "ok"
    assert calls["user_id"] == "u1"


@pytest.mark.asyncio
async def test_runtime_internal_spawn_denies_without_actor_user_id(monkeypatch):
    from aios.core.agent import AgentRuntime

    db = _SeatDB({"unlimited": True, "seats": {"u1": ["openai/gpt-4o-mini"]}})
    _patch_db(monkeypatch, db)
    agent = SimpleNamespace(
        id="a1", name="a", llm_config={"model": "openai/gpt-4o-mini"},
        system_prompt="", tools=[], governance_config={}, org_id="org1",
    )
    runtime = SimpleNamespace(
        agent=agent, tool_engine=SimpleNamespace(actor_user_id=""),
    )

    out = await AgentRuntime._spawn_subagent(runtime, "work")

    assert "seat identity unavailable" in out


@pytest.mark.asyncio
async def test_runtime_internal_spawn_allows_with_actor_user_id(monkeypatch):
    from aios.core.agent import AgentRuntime

    db = _SeatDB({"unlimited": True, "seats": {"u1": ["openai/gpt-4o-mini"]}})
    _patch_db(monkeypatch, db)
    _install_fake_process(monkeypatch)
    agent = SimpleNamespace(
        id="a1", name="a", llm_config={"model": "openai/gpt-4o-mini"},
        system_prompt="", tools=[], governance_config={}, org_id="org1",
    )
    runtime = SimpleNamespace(
        agent=agent, tool_engine=SimpleNamespace(actor_user_id="u1"),
    )

    out = await AgentRuntime._spawn_subagent(runtime, "work")

    assert out == "ok"


@pytest.mark.asyncio
async def test_runtime_constructor_actor_user_id_propagates_to_spawn(monkeypatch):
    from aios.core.agent import AgentRuntime
    import aios.core.subagent as subagent

    agent = SimpleNamespace(
        id="a1", name="a", llm_config={"model": "openai/gpt-4o-mini"},
        system_prompt="", tools=[], governance_config={}, org_id="org1",
        extra_data={}, agent_type="custom",
    )
    calls = {}

    async def _spawn(**kwargs):
        calls.update(kwargs)
        return SimpleNamespace(status="completed", output="ok", error="")

    monkeypatch.setattr(subagent.subagent_pool, "spawn", _spawn)

    runtime = AgentRuntime(agent, actor_user_id="u1")

    assert runtime.tool_engine.actor_user_id == "u1"
    assert await runtime._spawn_subagent("work") == "ok"
    assert calls["user_id"] == "u1"


@pytest.mark.asyncio
async def test_runtime_constructor_empty_actor_still_denies_seat_gated_org(monkeypatch):
    from aios.core.agent import AgentRuntime

    db = _SeatDB({"unlimited": True, "seats": {"u1": ["openai/gpt-4o-mini"]}})
    _patch_db(monkeypatch, db)
    agent = SimpleNamespace(
        id="a1", name="a", llm_config={"model": "openai/gpt-4o-mini"},
        system_prompt="", tools=[], governance_config={}, org_id="org1",
        extra_data={}, agent_type="custom",
    )

    runtime = AgentRuntime(agent, actor_user_id="")

    assert runtime.tool_engine.actor_user_id == ""
    out = await runtime._spawn_subagent("work")
    assert "seat identity unavailable" in out
