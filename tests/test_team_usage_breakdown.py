"""F3 team cost rollup - truthful estimate, org-scoped, membership-based."""

import datetime as dt

import pytest
from sqlalchemy import select

from aios.api.auth import _hash_password
from aios.core.limits import get_team_usage_breakdown
from aios.db.models import Agent, AgentMetric, Organization, Team, User, team_agents

# rollup filters to the current month; keep the fixtures in-month.
MONTH_PREFIX = dt.date.today().strftime("%Y-%m")


@pytest.mark.asyncio(loop_scope="function")
async def test_team_usage_breakdown_shared_unassigned_and_foreign_org(test_db_session, test_org):
    # foreign org noise
    foreign_org = Organization(name="Foreign", slug="foreign-org", extra_data={"plan": "pro"})
    test_db_session.add(foreign_org)
    await test_db_session.commit()
    await test_db_session.refresh(foreign_org)
    foreign_agent = Agent(org_id=foreign_org.id, name="Foreign Agent", agent_type="sdr", system_prompt="p")
    test_db_session.add(foreign_agent)
    await test_db_session.commit()
    await test_db_session.refresh(foreign_agent)
    foreign_team = Team(org_id=foreign_org.id, name="Foreign Team")
    test_db_session.add(foreign_team)
    await test_db_session.commit()
    await test_db_session.refresh(foreign_team)
    await test_db_session.execute(team_agents.insert().values(team_id=foreign_team.id, agent_id=foreign_agent.id, priority=0))
    test_db_session.add(AgentMetric(agent_id=foreign_agent.id, org_id=foreign_org.id, hour=f"{MONTH_PREFIX}-20-10", messages=9, tokens=999, errors=0, avg_response_ms=1, samples=1))
    await test_db_session.commit()

    a1 = Agent(org_id=test_org.id, name="Shared", agent_type="sdr", system_prompt="p")
    a2 = Agent(org_id=test_org.id, name="Solo", agent_type="sdr", system_prompt="p")
    a3 = Agent(org_id=test_org.id, name="Unassigned", agent_type="sdr", system_prompt="p")
    test_db_session.add_all([a1, a2, a3])
    await test_db_session.commit()
    for a in (a1, a2, a3):
        await test_db_session.refresh(a)

    t1 = Team(org_id=test_org.id, name="Team A")
    t2 = Team(org_id=test_org.id, name="Team B")
    test_db_session.add_all([t1, t2])
    await test_db_session.commit()
    await test_db_session.refresh(t1)
    await test_db_session.refresh(t2)
    await test_db_session.execute(team_agents.insert().values(team_id=t1.id, agent_id=a1.id, priority=0))
    await test_db_session.execute(team_agents.insert().values(team_id=t1.id, agent_id=a2.id, priority=0))
    await test_db_session.execute(team_agents.insert().values(team_id=t2.id, agent_id=a1.id, priority=0))  # shared
    test_db_session.add_all([
        AgentMetric(agent_id=a1.id, org_id=test_org.id, hour=f"{MONTH_PREFIX}-20-10", messages=2, tokens=100, errors=0, avg_response_ms=1, samples=1),
        AgentMetric(agent_id=a2.id, org_id=test_org.id, hour=f"{MONTH_PREFIX}-20-11", messages=1, tokens=50, errors=0, avg_response_ms=1, samples=1),
        AgentMetric(agent_id=a3.id, org_id=test_org.id, hour=f"{MONTH_PREFIX}-20-12", messages=3, tokens=30, errors=0, avg_response_ms=1, samples=1),
    ])
    await test_db_session.commit()

    out = await get_team_usage_breakdown(test_org.id, test_db_session)
    assert out["estimated"] is True
    assert out["source"] == "agent_metrics.estimate_cost+team_agents"
    assert out["shared_agent_double_counted"] is True
    assert "not invoice/real spend" in out["notes"].lower()

    by_name = {i["name"]: i for i in out["items"]}
    assert set(by_name.keys()) == {"Team A", "Team B", "unassigned"}
    assert by_name["Team A"]["tokens"] == 150
    assert by_name["Team B"]["tokens"] == 100  # shared agent counted
    assert by_name["unassigned"]["tokens"] == 30
    assert {a["agent_id"] for a in by_name["Team A"]["agents"]} == {a1.id, a2.id}
    assert {a["agent_id"] for a in by_name["Team B"]["agents"]} == {a1.id}
    assert {a["agent_id"] for a in by_name["unassigned"]["agents"]} == {a3.id}
    # foreign org data must not leak
    assert "Foreign Team" not in by_name
    assert all("Foreign Agent" not in str(i) for i in out["items"])


@pytest.mark.asyncio(loop_scope="function")
async def test_team_usage_api_org_isolation(auth_client, async_client, test_db_session, test_org, second_org):
    a = Agent(org_id=test_org.id, name="A1", agent_type="sdr", system_prompt="p")
    t = Team(org_id=test_org.id, name="T1")
    test_db_session.add_all([a, t])
    await test_db_session.commit()
    await test_db_session.refresh(a)
    await test_db_session.refresh(t)
    await test_db_session.execute(team_agents.insert().values(team_id=t.id, agent_id=a.id, priority=0))
    test_db_session.add(AgentMetric(agent_id=a.id, org_id=test_org.id, hour=f"{MONTH_PREFIX}-20-10", messages=1, tokens=10, errors=0, avg_response_ms=1, samples=1))
    await test_db_session.commit()

    r = await auth_client.get("/api/analytics/usage/teams")
    assert r.status_code == 200
    body = r.json()
    assert body["estimated"] is True
    assert any(i["name"] == "T1" for i in body["items"])

    # second org user should not see first org teams
    user2 = User(email="u2@other.com", hashed_password=_hash_password("testpass123"), org_id=second_org.id, role="admin")
    test_db_session.add(user2)
    await test_db_session.commit()
    await test_db_session.refresh(user2)
    import jwt
    from datetime import datetime, timedelta, timezone
    token = jwt.encode({"sub": user2.id, "org": second_org.id, "type": "access", "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(minutes=60)}, "test-secret", algorithm="HS256")
    async_client.headers.update({"Authorization": f"Bearer {token}"})
    r2 = await async_client.get("/api/analytics/usage/teams")
    assert r2.status_code == 200
    names = {i["name"] for i in r2.json()["items"]}
    assert "T1" not in names
