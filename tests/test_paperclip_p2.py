"""Paperclip P2: private tasks, connection permissions, skill test,
team package roundtrip, external HTTP agent adapter."""

import json
from types import SimpleNamespace

import pytest


def _ns(**kw):
    return SimpleNamespace(**kw)


# --- private tasks ----------------------------------------------------------

def test_task_visibility_helpers():
    from aios.governance.ocp import can_agent_work_task, can_user_see_task, task_visibility

    public = _ns(permissions={})
    assert task_visibility(public) is None
    assert can_user_see_task(public, "anyone")
    assert can_agent_work_task(public, "any-agent")

    private = _ns(permissions={
        "visibility": "private", "agent_ids": ["a1"], "user_ids": ["u1"],
    })
    assert task_visibility(private) == {"agent_ids": ["a1"], "user_ids": ["u1"]}
    assert can_user_see_task(private, "u1")
    assert not can_user_see_task(private, "u2")
    assert can_user_see_task(private, "u2", is_founder=True)
    assert can_agent_work_task(private, "a1")
    assert not can_agent_work_task(private, "a2")

    # No agent list = any authorized agent may work it.
    open_agents = _ns(permissions={"visibility": "private", "agent_ids": [], "user_ids": []})
    assert can_agent_work_task(open_agents, "whoever")
    assert not can_user_see_task(open_agents, "u1")
    assert can_user_see_task(open_agents, "u1", is_founder=True)


# --- connection permissions -------------------------------------------------

def test_connection_permission_sets():
    from aios.core.connection_permissions import connection_permission_sets

    ask, deny = connection_permission_sets({
        "connection_permissions": {
            "send_whatsapp": "ask", "delete_record": "DENY", "read_crm": "allow",
        }
    })
    assert ask == {"send_whatsapp"}
    assert deny == {"delete_record"}
    assert connection_permission_sets(None) == (set(), set())
    assert connection_permission_sets({"connection_permissions": "junk"}) == (set(), set())


# --- skill test endpoint ----------------------------------------------------

@pytest.mark.asyncio
async def test_skill_test_endpoint_records_evalrun(monkeypatch):
    from aios.api import skills as skills_api
    from aios.api.skills import SkillTestRequest, test_skill

    skill = _ns(
        id="s1", org_id="o1", agent_id="a1", name="Qualify",
        content="Qualify leads step by step.", description="", skill_type="tool_pattern",
        input_schema={}, tags=[], status="published",
    )
    agent = _ns(id="a1", org_id="o1", llm_config={"model": "m1"})

    async def _fake_get(skill_id, org_id=""):
        return skill if skill_id == "s1" else None

    monkeypatch.setattr(skills_api.skill_store, "get", _fake_get)

    added = []

    class _FakeDB:
        async def get(self, cls, pk):
            return agent if pk == "a1" else None

        def add(self, row):
            added.append(row)

        async def commit(self):
            pass

    async def _fake_run(agent_obj, instruction, db):
        assert "Qualify leads" in instruction and "Lead X" in instruction
        return "Qualified Lead X: fit."

    monkeypatch.setattr(skills_api, "_run_skill_test_output", _fake_run)

    user = _ns(id="u1", org_id="o1")
    out = await test_skill("s1", SkillTestRequest(prompt="Lead X"), user=user, db=_FakeDB())
    assert out["ok"] is True and out["avg_score"] == 1.0
    assert out["output"].startswith("Qualified Lead X")
    assert len(added) == 1 and added[0].avg_score == 1.0
    assert added[0].extra_data["kind"] == "skill_test"

    async def _fake_run_empty(agent_obj, instruction, db):
        return ""

    monkeypatch.setattr(skills_api, "_run_skill_test_output", _fake_run_empty)
    out2 = await test_skill("s1", SkillTestRequest(prompt="Lead Y"), user=user, db=_FakeDB())
    assert out2["ok"] is False and out2["avg_score"] == 0.0


# --- team package roundtrip -------------------------------------------------

@pytest.mark.asyncio
async def test_team_package_export_import_roundtrip():
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from aios.core.team_package import export_team_package, import_team_package, preview_team_package
    from aios.db.models import Agent, Base, Organization, Skill, Team, team_agents

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Base.metadata.tables[n]
        for n in ("organizations", "agents", "teams", "team_agents", "skills")
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    sess = AsyncSession(engine, expire_on_commit=False)

    sess.add(Organization(id="o1", name="One", slug="one", extra_data={"plan": "unlimited"}))
    sess.add(Organization(id="o2", name="Two", slug="two", extra_data={"plan": "unlimited"}))
    await sess.flush()
    boss = Agent(id="boss1", org_id="o1", name="Boss", agent_type="manager",
                 system_prompt="Lead.", llm_config={"model": "m1", "api_key": "sk-live-123"},
                 tools=[], governance_config={"nested": {"auth_token": "tok-9"}},
                 extra_data={}, status="active")
    worker = Agent(id="w1", org_id="o1", name="Worker", agent_type="custom",
                   system_prompt="Work.", llm_config={"model": "m2"}, tools=["x"],
                   governance_config={}, extra_data={}, status="active",
                   reports_to="boss1")
    sess.add_all([boss, worker])
    await sess.flush()
    team = Team(id="t1", org_id="o1", name="Alpha", routing_strategy="supervisor",
                manager_agent_id="boss1", extra_data={})
    sess.add(team)
    await sess.flush()
    await sess.execute(team_agents.insert().values(team_id="t1", agent_id="boss1"))
    await sess.execute(team_agents.insert().values(team_id="t1", agent_id="w1"))
    sess.add(Skill(id="sk1", org_id="o1", agent_id="w1", name="Qualify",
                   description="d", skill_type="tool_pattern", content="Steps.",
                   input_schema={}, tags=[], status="published"))
    await sess.commit()

    pkg = await export_team_package(sess, "o1", "t1")
    blob = json.dumps(pkg)
    assert "sk-live-123" not in blob and "tok-9" not in blob, "secrets must be scrubbed"
    assert pkg["manifest"]["scrubbed_fields"]
    assert "agents/worker/AGENT.md" in pkg["files"]
    assert pkg["manifest"]["team"]["manager_slug"] == "boss"

    # Preview against the source org: everything collides.
    prev = await preview_team_package(sess, "o1", pkg)
    assert prev["team_collision"] is True
    assert all(a["collision"] for a in prev["agents"])

    # Import into org2 paused by default.
    res = await import_team_package(sess, "o2", pkg, collision="rename", activate=False)
    await sess.commit()
    assert res["team_created"] is True
    assert len(res["created_agents"]) == 2
    new_team = await sess.get(Team, res["team_id"])
    assert new_team.manager_agent_id is not None
    from sqlalchemy import select as _sel

    member_rows = (
        await sess.execute(
            _sel(Agent)
            .join(team_agents, team_agents.c.agent_id == Agent.id)
            .where(team_agents.c.team_id == new_team.id)
        )
    ).scalars().all()
    imported = {a.name: a for a in member_rows}
    assert set(imported) == {"Boss", "Worker"}
    assert imported["Boss"].status == "draft" and imported["Worker"].status == "draft"
    assert imported["Worker"].reports_to == imported["Boss"].id
    assert imported["Worker"].llm_config.get("api_key", "") == ""

    # Re-import with skip: agents reused, nothing new created.
    res2 = await import_team_package(sess, "o2", pkg, collision="skip", activate=False)
    await sess.commit()
    assert res2["created_agents"] == [] and len(res2["reused_agents"]) == 2
    await engine.dispose()


# --- external HTTP agent ----------------------------------------------------

class _FakeRedisPool:
    def __init__(self):
        self.store = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value
        return True

    async def delete(self, key):
        self.store.pop(key, None)
        return 1


def _ext_agent(**extra):
    base = {"webhook_url": "http://ext.local/run"}
    base.update(extra)
    return _ns(
        id="a1", org_id="o1", agent_type="external_http",
        extra_data=base, governance_config={}, llm_config={},
    )


@pytest.mark.asyncio
async def test_external_agent_sync_and_async_callback(monkeypatch):
    import asyncio as _asyncio

    import httpx

    from aios.core.external_agent import ExternalHttpAgent, verify_and_store_callback

    import aios.tasks.queue as queue_mod

    fake_redis = _FakeRedisPool()

    async def _pool():
        return fake_redis

    monkeypatch.setattr(queue_mod, "get_redis_pool", _pool, raising=False)

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        captured.update(payload)
        if payload.get("instruction") == "sync please":
            return httpx.Response(200, json={"output": "sync done"})
        return httpx.Response(202, json={"accepted": True})

    agent = _ext_agent()
    runner = ExternalHttpAgent(agent, transport=httpx.MockTransport(handler))
    assert await runner.run("conv1", "sync please") == "sync done"
    assert captured["agent_id"] == "a1" and captured["callback"]["token"]

    # Async: 202 -> callback with the per-run token delivers the result.
    task = _asyncio.create_task(runner.run("conv1", "long task"))
    for _ in range(100):
        await _asyncio.sleep(0.02)
        if captured.get("instruction") == "long task":
            break
    task_id = captured["task_id"]
    token = captured["callback"]["token"]
    assert await verify_and_store_callback(task_id, "wrong-token", "x", None) is False
    assert await verify_and_store_callback(task_id, token, "async result", None) is True
    assert await _asyncio.wait_for(task, timeout=10) == "async result"


@pytest.mark.asyncio
async def test_external_agent_errors(monkeypatch):
    import httpx

    from aios.core.external_agent import ExternalAgentError, ExternalHttpAgent, is_external_agent

    agent = _ext_agent()
    assert is_external_agent(agent)
    assert not is_external_agent(_ns(agent_type="custom"))

    no_url = _ext_agent(webhook_url="")
    with pytest.raises(ExternalAgentError):
        await ExternalHttpAgent(no_url).run("c", "hi")

    def handler_500(request):
        return httpx.Response(500, text="boom")

    runner = ExternalHttpAgent(agent, transport=httpx.MockTransport(handler_500))
    with pytest.raises(ExternalAgentError, match="500"):
        await runner.run("c", "hi")

    def handler_empty(request):
        return httpx.Response(200, json={"output": "  "})

    runner2 = ExternalHttpAgent(agent, transport=httpx.MockTransport(handler_empty))
    with pytest.raises(ExternalAgentError, match="empty"):
        await runner2.run("c", "hi")
