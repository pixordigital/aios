"""REST conversation turns run in the worker, not inside the request."""

import pytest
import pytest_asyncio
from sqlalchemy import select

from aios.db.models import Agent, Conversation, Message, Team


@pytest_asyncio.fixture(loop_scope="function")
async def agent_conv(test_db_session, test_org):
    agent = Agent(
        org_id=test_org.id,
        name="Turn Agent",
        agent_type="custom",
        llm_config={"model": "test/model"},
        system_prompt="p",
        tools=[],
        # Non-autonomous: these tests exercise the plain AgentRuntime path.
        governance_config={"autonomous": False},
    )
    test_db_session.add(agent)
    await test_db_session.commit()
    await test_db_session.refresh(agent)

    conv = Conversation(org_id=test_org.id, channel="web", agent_id=agent.id)
    test_db_session.add(conv)
    await test_db_session.commit()
    await test_db_session.refresh(conv)
    return agent, conv


async def _user_message(session, conv, org_id, text="hello"):
    msg = Message(conversation_id=conv.id, org_id=org_id, role="user", content=text)
    session.add(msg)
    await session.commit()
    await session.refresh(msg)
    return msg


@pytest.mark.asyncio(loop_scope="function")
async def test_send_message_enqueues_instead_of_running(auth_client, monkeypatch):
    seen = {}

    async def fake_enqueue(name, payload, **kw):
        seen["name"] = name
        seen["payload"] = payload
        return object()

    def _no_runtime(*a, **kw):
        raise AssertionError("the API request ran the agent inline")

    monkeypatch.setattr("aios.tasks.queue.enqueue_task", fake_enqueue)
    monkeypatch.setattr("aios.core.agent.AgentRuntime", _no_runtime)

    created = await auth_client.post("/api/conversations", json={"channel": "web"})
    conv_id = created.json()["id"]
    response = await auth_client.post(
        f"/api/conversations/{conv_id}/messages", json={"content": "Hello"}
    )

    assert response.status_code == 200
    assert response.json()["reply"] is None
    assert seen["name"] == "aios.tasks.jobs.conversation_turn_job"
    assert seen["payload"]["conversation_id"] == conv_id
    assert seen["payload"]["text"] == "Hello"
    assert seen["payload"]["user_id"]



def _fake_runtime(persists: bool, reply: str = "hi there"):
    class _Runtime:
        instances = []

        def __init__(self, agent, *a, **kw):
            self.agent = agent
            self.actor_user_id = kw.get("actor_user_id", "")
            self.__class__.instances.append(self)

        async def run(self, conversation_id, text, db=None):
            if persists:
                db.add(
                    Message(
                        conversation_id=conversation_id,
                        org_id=self.agent.org_id,
                        role="assistant",
                        content=reply,
                        agent_id=self.agent.id,
                    )
                )
                await db.commit()
            return reply

    return _Runtime


async def _run_turn(session, agent, conv, msg, user_id="u1"):
    from aios.tasks.jobs import conversation_turn_job

    return await conversation_turn_job(
        None,
        {
            "message_id": msg.id,
            "conversation_id": conv.id,
            "text": msg.content,
            "org_id": agent.org_id,
            "user_id": user_id,
        },
    )


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_is_idempotent_and_does_not_duplicate_the_reply(
    test_db_session, test_org, agent_conv, monkeypatch
):
    agent, conv = agent_conv
    monkeypatch.setattr("aios.core.agent.AgentRuntime", _fake_runtime(persists=True))
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg) == {"ok": True}
    # ARQ retry of the same job must not run or write again.
    assert await _run_turn(test_db_session, agent, conv, msg) == {"skipped": "already done"}

    rows = (
        await test_db_session.execute(
            select(Message).where(
                Message.conversation_id == conv.id, Message.role == "assistant"
            )
        )
    ).scalars().all()
    assert len(rows) == 1, "runtime row was duplicated by the job"


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_writes_reply_when_runtime_did_not(
    test_db_session, test_org, agent_conv, monkeypatch
):
    agent, conv = agent_conv
    monkeypatch.setattr("aios.core.agent.AgentRuntime", _fake_runtime(persists=False))
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg) == {"ok": True}

    rows = (
        await test_db_session.execute(
            select(Message).where(
                Message.conversation_id == conv.id, Message.role == "assistant"
            )
        )
    ).scalars().all()
    assert [r.content for r in rows] == ["hi there"]


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_passes_actor_user_id_to_runtime(
    test_db_session, test_org, agent_conv, monkeypatch
):
    agent, conv = agent_conv
    rt = _fake_runtime(persists=True)
    rt.instances.clear()
    monkeypatch.setattr("aios.core.agent.AgentRuntime", rt)
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg, user_id="user-42") == {"ok": True}

    assert rt.instances
    assert rt.instances[0].actor_user_id == "user-42"


@pytest_asyncio.fixture(loop_scope="function")
async def both_bound_conv(test_db_session, test_org, agent_conv):
    """Conversation with BOTH agent_id and team_id (the prod both-bound shape:
    _process_inbound_once copies conn.agent_id and conn.team_id onto conv)."""
    agent, _conv = agent_conv
    other = Agent(
        org_id=test_org.id,
        name="Team Member",
        agent_type="custom",
        llm_config={"model": "test/model"},
        system_prompt="p",
        tools=[],
        governance_config={"autonomous": False},
    )
    test_db_session.add(other)
    await test_db_session.commit()
    await test_db_session.refresh(other)
    team = Team(org_id=test_org.id, name="Both Team", agents=[other])
    test_db_session.add(team)
    await test_db_session.commit()
    await test_db_session.refresh(team)
    conv = Conversation(
        org_id=test_org.id, channel="web", agent_id=agent.id, team_id=team.id
    )
    test_db_session.add(conv)
    await test_db_session.commit()
    await test_db_session.refresh(conv)
    return agent, other, team, conv


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_both_bound_conversation_runs_direct_agent_not_team(
    test_db_session, test_org, both_bound_conv, monkeypatch
):
    """process_inbound (webhook) picks conn.agent_id over conn.team_id; the
    worker turn must do the same for conv.agent_id over conv.team_id."""
    agent, _other, _team, conv = both_bound_conv
    rt = _fake_runtime(persists=False, reply="direct agent wins")
    rt.instances.clear()
    monkeypatch.setattr("aios.core.agent.AgentRuntime", rt)

    def _no_team(*a, **kw):
        raise AssertionError("both-bound turn routed to TeamOrchestrator")

    monkeypatch.setattr("aios.core.orchestrator.TeamOrchestrator", _no_team)
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg) == {"ok": True}
    assert rt.instances and rt.instances[0].agent.id == agent.id
    rows = (
        await test_db_session.execute(
            select(Message).where(
                Message.conversation_id == conv.id, Message.role == "assistant"
            )
        )
    ).scalars().all()
    assert [r.content for r in rows] == ["direct agent wins"]


@pytest.mark.asyncio(loop_scope="function")
async def test_stream_both_bound_conversation_runs_direct_agent_not_team(
    auth_client, test_db_session, test_org, both_bound_conv, monkeypatch
):
    """The SSE stream endpoint had the same team-first inversion."""
    agent, _other, _team, conv = both_bound_conv

    class _StreamRuntime:
        instances = []

        def __init__(self, agent_model, *a, **kw):
            self.agent = agent_model
            self.__class__.instances.append(self)

        async def run_stream(self, conversation_id, text, db=None):
            yield {"type": "token", "content": "direct stream wins"}
            yield {"type": "done"}

    monkeypatch.setattr("aios.api.conversations.AgentRuntime", _StreamRuntime)

    def _no_team(*a, **kw):
        raise AssertionError("both-bound stream routed to TeamOrchestrator")

    monkeypatch.setattr("aios.api.conversations.TeamOrchestrator", _no_team)
    response = await auth_client.post(
        f"/api/conversations/{conv.id}/messages/stream", json={"content": "Hello"}
    )
    assert response.status_code == 200
    assert "direct stream wins" in response.text
    assert _StreamRuntime.instances
    assert _StreamRuntime.instances[0].agent.id == agent.id


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_both_bound_multi_mode_runs_team_not_direct_agent(
    test_db_session, test_org, both_bound_conv, monkeypatch
):
    """Org setup 'multi' flips precedence: both-bound conv runs the team."""
    _agent, _other, team, conv = both_bound_conv
    test_org.extra_data = {"agent_mode": "multi"}
    await test_db_session.commit()

    class _FakeOrch:
        def __init__(self, team_obj, available, **kw):
            self.team = team_obj

        async def handle_message(self, conversation_id, text, db=None):
            return "team wins in multi mode"

    def _no_direct(*a, **kw):
        raise AssertionError("multi mode routed to direct AgentRuntime")

    monkeypatch.setattr("aios.core.orchestrator.TeamOrchestrator", _FakeOrch)
    monkeypatch.setattr("aios.core.agent.AgentRuntime", _no_direct)
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, _agent, conv, msg) == {"ok": True}
    rows = (
        await test_db_session.execute(
            select(Message).where(
                Message.conversation_id == conv.id, Message.role == "assistant"
            )
        )
    ).scalars().all()
    assert [r.content for r in rows] == ["team wins in multi mode"]


@pytest_asyncio.fixture(loop_scope="function")
async def team_only_conv(test_db_session, test_org, agent_conv):
    """Team-only conversation with TWO members (prod teams are single-member;
    this exercises the multi-member pool the opt-in path depends on)."""
    agent, _conv = agent_conv
    other = Agent(
        org_id=test_org.id,
        name="Second Member",
        agent_type="custom",
        llm_config={"model": "test/model"},
        system_prompt="p",
        tools=[],
        governance_config={"autonomous": False},
    )
    test_db_session.add(other)
    await test_db_session.commit()
    await test_db_session.refresh(other)
    team = Team(org_id=test_org.id, name="Pair Team", agents=[agent, other])
    test_db_session.add(team)
    await test_db_session.commit()
    await test_db_session.refresh(team)
    conv = Conversation(org_id=test_org.id, channel="web", team_id=team.id)
    test_db_session.add(conv)
    await test_db_session.commit()
    await test_db_session.refresh(conv)
    return agent, other, team, conv


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_team_only_conversation_runs_orchestrator_with_full_pool(
    test_db_session, test_org, team_only_conv, monkeypatch
):
    """No agent_id -> TeamOrchestrator gets BOTH members; its reply is written
    and no direct AgentRuntime failover runs."""
    agent, other, team, conv = team_only_conv

    class _FakeOrch:
        instances = []

        def __init__(self, team_obj, available, **kw):
            self.team = team_obj
            self.available = list(available)
            _FakeOrch.instances.append(self)

        async def handle_message(self, conversation_id, text, db=None):
            return "team reply"

    def _no_direct(*a, **kw):
        raise AssertionError("team reply existed; direct failover must not run")

    monkeypatch.setattr("aios.core.orchestrator.TeamOrchestrator", _FakeOrch)
    monkeypatch.setattr("aios.core.agent.AgentRuntime", _no_direct)
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg) == {"ok": True}
    assert _FakeOrch.instances and _FakeOrch.instances[0].team.id == team.id
    assert {a.id for a in _FakeOrch.instances[0].available} == {agent.id, other.id}
    rows = (
        await test_db_session.execute(
            select(Message).where(
                Message.conversation_id == conv.id, Message.role == "assistant"
            )
        )
    ).scalars().all()
    assert [r.content for r in rows] == ["team reply"]


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_team_pool_excludes_archived_members(
    test_db_session, test_org, team_only_conv, monkeypatch
):
    """Archived members are paper roster only: restored prod teams list
    archived agents, but routing must never execute them."""
    agent, other, team, conv = team_only_conv
    other.status = "archived"
    await test_db_session.commit()

    class _FakeOrch:
        instances = []

        def __init__(self, team_obj, available, **kw):
            self.available = list(available)
            _FakeOrch.instances.append(self)

        async def handle_message(self, conversation_id, text, db=None):
            return "team reply"

    monkeypatch.setattr("aios.core.orchestrator.TeamOrchestrator", _FakeOrch)
    monkeypatch.setattr("aios.core.agent.AgentRuntime", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("direct failover ran")))
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg) == {"ok": True}
    assert {a.id for a in _FakeOrch.instances[0].available} == {agent.id}


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_team_pool_includes_archived_in_multi_mode(
    test_db_session, test_org, team_only_conv, monkeypatch
):
    """Multi mode is teams-live opt-in: archived roster members are routable
    there (agents stay archived for autonomous selectors)."""
    agent, other, team, conv = team_only_conv
    other.status = "archived"
    test_org.extra_data = {"agent_mode": "multi"}
    await test_db_session.commit()

    class _FakeOrch:
        instances = []

        def __init__(self, team_obj, available, **kw):
            self.available = list(available)
            _FakeOrch.instances.append(self)

        async def handle_message(self, conversation_id, text, db=None):
            return "team reply"

    monkeypatch.setattr("aios.core.orchestrator.TeamOrchestrator", _FakeOrch)
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg) == {"ok": True}
    assert {a.id for a in _FakeOrch.instances[0].available} == {agent.id, other.id}


@pytest.mark.asyncio(loop_scope="function")
async def test_turn_multi_pool_excludes_business_coordinator(
    test_db_session, test_org, team_only_conv, monkeypatch
):
    """In multi the coordinator (business_setup marker) must not be in the
    team pool — otherwise the supervisor can pick the generalist over the
    specialist. Single mode keeps him (he does it all there)."""
    agent, other, team, conv = team_only_conv
    agent.extra_data = {"business_setup": "business_orchestrator", "business_key": "business_orchestrator"}
    other.status = "archived"
    test_org.extra_data = {"agent_mode": "multi"}
    await test_db_session.commit()

    class _FakeOrch:
        instances = []

        def __init__(self, team_obj, available, **kw):
            self.available = list(available)
            _FakeOrch.instances.append(self)

        async def handle_message(self, conversation_id, text, db=None):
            return "specialist reply"

    monkeypatch.setattr("aios.core.orchestrator.TeamOrchestrator", _FakeOrch)
    msg = await _user_message(test_db_session, conv, test_org.id)

    assert await _run_turn(test_db_session, agent, conv, msg) == {"ok": True}
    assert {a.id for a in _FakeOrch.instances[0].available} == {other.id}
