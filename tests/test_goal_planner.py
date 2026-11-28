"""plan_from_goal — deterministic, real rows only, no writes."""

import pytest

pytest.importorskip("aios.core.business_run", reason="business_run module not landed yet")

from sqlalchemy import select  # noqa: E402

from aios.core.goal_planner import plan_from_goal  # noqa: E402
from aios.db.backends.sqlalchemy_backend import SQLAlchemyBackend  # noqa: E402
from aios.db.models import Agent, User  # noqa: E402
from aios.governance.ocp import Department, DepartmentMember, OrgGoal  # noqa: E402

ESCALATION = (
    "Escalate out-of-scope work to notify_human; "
    "never send/pay/publish externally without approval."
)


@pytest.fixture
async def planner_rows(test_session, test_org, test_user):
    db = SQLAlchemyBackend(test_session)
    # Deliberately not in priority order.
    specs = [
        ("finance", "Finance", "fin-agent", "Finance agent"),
        ("sales", "Sales", "sales-agent", "Sales agent"),
        ("operations", "Operations", None, None),
        ("extra", "Extra", "extra-agent", "Extra agent"),
    ]
    depts = {}
    agents = {}
    for slug, name, agent_name, _title in specs:
        dept = Department(org_id=test_org.id, slug=slug, name=name, is_active=True)
        test_session.add(dept)
        await test_session.flush()
        depts[slug] = dept
        if agent_name:
            agent = Agent(org_id=test_org.id, name=agent_name, status="active")
            test_session.add(agent)
            await test_session.flush()
            agents[slug] = agent
            test_session.add(
                DepartmentMember(
                    org_id=test_org.id, department_id=dept.id, member_type="agent",
                    agent_id=agent.id, is_active=True,
                )
            )
    goal = OrgGoal(
        org_id=test_org.id, title="Grow qualified leads",
        description="Review supplied inbound records.", metric_name="qualified_leads",
        baseline=1, target=10, current=3, status="active",
    )
    test_session.add(goal)
    await test_session.commit()
    await test_session.refresh(goal)
    return {"db": db, "goal": goal, "depts": depts, "agents": agents, "org": test_org}


@pytest.mark.asyncio(loop_scope="function")
async def test_plan_is_deterministic_read_only_and_uses_real_rows(planner_rows, test_user, test_session):
    db, goal = planner_rows["db"], planner_rows["goal"]
    before = {
        model: len((await db.execute(select(model))).scalars().all())
        for model in (Department, Agent, DepartmentMember, OrgGoal)
    }

    first = await plan_from_goal(db, goal.id, test_user.id)
    second = await plan_from_goal(db, goal.id, test_user.id)

    assert first == second
    assert first.org_slug == planner_rows["org"].slug
    assert first.title == "Run: Grow qualified leads"
    assert first.goal_id == goal.id
    assert first.version == "1"
    assert [s.kind for s in first.steps] == ["agent", "agent", "agent"]
    assert [s.department for s in first.steps] == ["sales", "operations", "finance"]
    assert [s.agent for s in first.steps] == ["sales-agent", None, "fin-agent"]
    for step in first.steps:
        assert "Grow qualified leads" in step.instruction
        assert "Review supplied inbound records." in step.instruction
        assert "target: 10; current: 3" in step.instruction
        assert ESCALATION in step.instruction
    assert not test_session.new
    assert not test_session.dirty
    after = {
        model: len((await db.execute(select(model))).scalars().all())
        for model in (Department, Agent, DepartmentMember, OrgGoal)
    }
    assert before == after


@pytest.mark.asyncio(loop_scope="function")
async def test_inactive_goal_cannot_be_planned(planner_rows, test_user, test_session):
    planner_rows["goal"].status = "paused"
    await test_session.commit()
    with pytest.raises(ValueError, match="not active"):
        await plan_from_goal(planner_rows["db"], planner_rows["goal"].id, test_user.id)


@pytest.mark.asyncio(loop_scope="function")
async def test_business_step_only_when_explicit(planner_rows, test_user):
    db, goal = planner_rows["db"], planner_rows["goal"]
    plain = await plan_from_goal(db, goal.id, test_user.id)
    assert all(s.kind == "agent" for s in plain.steps)

    with_action = await plan_from_goal(
        db, goal.id, test_user.id,
        safe_business_action={
            "adapter": "crm_internal",
            "action": "add_activity",
            "payload": {"summary": "run note"},
        },
    )
    business = [s for s in with_action.steps if s.kind == "business"]
    assert len(business) == 1
    assert business[0].adapter == "crm_internal"
    assert business[0].action == "add_activity"
    assert business[0].payload == {"summary": "run note"}

    for bad in ({"adapter": "", "action": "add_activity"}, {"adapter": "crm_internal"}):
        with pytest.raises(ValueError, match="adapter and action"):
            await plan_from_goal(db, goal.id, test_user.id, safe_business_action=bad)


@pytest.mark.asyncio(loop_scope="function")
async def test_foreign_actor_cannot_plan_goal(planner_rows, second_org, test_session):
    other = User(
        email="other@example.com", hashed_password="not-used", org_id=second_org.id,
        role="admin",
    )
    test_session.add(other)
    await test_session.commit()
    with pytest.raises(ValueError, match="another organization"):
        await plan_from_goal(planner_rows["db"], planner_rows["goal"].id, other.id)
