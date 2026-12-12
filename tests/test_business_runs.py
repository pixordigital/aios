"""Business runs: approved plans, fail-closed gates and durable receipts."""

from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from aios.config import settings
from aios.core.business_run import (
    BusinessRunSpec,
    BusinessStep,
    advance_business_run,
    advance_ready_business_runs,
    create_business_run,
    plan_hash,
    run_business_run,
)
from aios.core.crm_intelligence import InteractionEvent
from aios.db.models import Agent, Organization
from aios.governance.ocp import (
    DECISION_PROTOCOL_FIELDS,
    DecisionRecord,
    Department,
    OrgEvent,
    OrgGoal,
    SharedTask,
    decide,
)

from aios.main import app

# Production wiring lives in router.py (outside this scope); mount here only
# when absent so API tests exercise the same routes without double-registering.
if not any(getattr(r, "path", "").startswith("/api/business-runs") for r in app.routes):
    from aios.api.business_runs import router as _business_runs_router

    app.include_router(_business_runs_router)


@pytest.fixture
async def plan_env(test_session, test_org, test_user):
    dept = Department(org_id=test_org.id, name="Sales", slug="sales")
    agent = Agent(org_id=test_org.id, name="sales-sdr", status="active")
    goal = OrgGoal(
        org_id=test_org.id,
        title="Book meetings",
        description="Reach qualified calls from the approved plan",
    )
    test_session.add_all([dept, agent, goal])
    await test_session.commit()
    await test_session.refresh(dept)
    await test_session.refresh(agent)
    await test_session.refresh(goal)
    return SimpleNamespace(
        org=test_org, user=test_user, dept=dept, agent=agent, goal=goal
    )


def _spec(*steps: BusinessStep, goal_id: str | None = None) -> BusinessRunSpec:
    return BusinessRunSpec(
        org_slug="test-org",
        title="Approved pipeline run",
        goal_id=goal_id,
        steps=list(steps),
    )


async def _approved_run(test_session, env: SimpleNamespace, spec: BusinessRunSpec):
    created = await create_business_run(test_session, spec, env.user.id)
    await test_session.commit()
    decision = await test_session.get(DecisionRecord, created["decision_id"])
    assert set(decision.justification) == set(DECISION_PROTOCOL_FIELDS)
    decide(decision, approve=True, founder_id=env.user.id)
    await test_session.commit()
    return created, decision


@pytest.mark.asyncio
async def test_api_rejects_org_slug_mismatch(auth_client, plan_env):
    body = _spec(
        BusinessStep(
            kind="business", name="Log", adapter="crm_internal",
            action="add_activity", payload={"summary": "x"},
        )
    ).model_dump(mode="json")
    body["org_slug"] = "foreign-org"
    response = await auth_client.post("/api/business-runs", json=body)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_approved_plan_dispatches_agent_step(test_session, plan_env, monkeypatch):
    dispatched = []

    async def _fake_dispatch(task, org_id):
        dispatched.append((task.id, org_id, task.status))

    monkeypatch.setattr("aios.api.ocp._dispatch_task_if_agent", _fake_dispatch)
    spec = _spec(
        BusinessStep(
            kind="agent",
            name="Draft outreach",
            agent=plan_env.agent.name,
            department=plan_env.dept.slug,
            instruction="Use {{goal.title}}: {{goal.description}}",
            expected_deliverable="draft sequence",
        ),
        goal_id=plan_env.goal.id,
    )
    created, _decision = await _approved_run(test_session, plan_env, spec)

    result = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    await test_session.commit()

    assert result["ok"] is True
    assert result["status"] == "dispatched"
    child = await test_session.get(SharedTask, result["task_id"])
    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert child.status == "ready"
    assert child.owner_type == "agent" and child.owner_id == plan_env.agent.id
    assert child.responsible_department_id == plan_env.dept.id
    assert child.inputs == {"business_run_id": created["run_task_id"], "step_index": 0}
    assert child.objective == (
        "Use Book meetings: Reach qualified calls from the approved plan"
    )
    assert parent.status == "in_progress"
    assert parent.inputs["business_run"]["step_states"] == [
        {"index": 0, "kind": "agent", "task_id": child.id, "status": "dispatched"}
    ]
    assert dispatched == [(child.id, plan_env.org.id, "ready")]


@pytest.mark.asyncio
async def test_business_step_executes_once_with_durable_receipt(test_session, plan_env, monkeypatch, stub_crm_adapter):
    import aios.core.business_execution_service as svc_mod

    monkeypatch.setattr(settings, "execution_approved_adapters", "crm_internal")
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE", None)
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE_KIND", "unknown")
    spec = _spec(
        BusinessStep(
            kind="business",
            name="Log outreach",
            adapter="crm_internal",
            action="add_activity",
            payload={"summary": "{{goal.title}}", "notes": "hidden secret"},
        ),
        goal_id=plan_env.goal.id,
    )
    created, _decision = await _approved_run(test_session, plan_env, spec)
    digest = plan_hash(spec)
    expected_key = f"business-run:{created['run_task_id']}:0:{digest[:8]}"

    first = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    await test_session.commit()
    assert first["ok"] is True and first["status"] == "completed"
    assert first["receipt"]["idempotency_key"] == expected_key

    activities = (
        await test_session.execute(
            select(InteractionEvent).where(InteractionEvent.org_id == plan_env.org.id)
        )
    ).scalars().all()
    assert len(activities) == 1
    assert activities[0].summary == "Book meetings"

    parent = await test_session.get(SharedTask, created["run_task_id"])
    receipts = parent.inputs["business_run"]["receipts"]
    assert len(receipts) == 1
    assert set(receipts[0]) == {
        "index", "adapter", "action", "idempotency_key", "status", "detail", "ok"
    }
    assert receipts[0]["ok"] is True
    assert "hidden secret" not in str(receipts)
    assert parent.status == "review"

    second = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    await test_session.commit()
    assert second["status"] == "completed"
    activities_after = (
        await test_session.execute(
            select(func.count()).select_from(InteractionEvent).where(
                InteractionEvent.org_id == plan_env.org.id
            )
        )
    ).scalar_one()
    assert activities_after == 1
    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert len(parent.inputs["business_run"]["receipts"]) == 1


@pytest.mark.asyncio
async def test_unapproved_plan_fails_closed_without_step_writes(test_session, plan_env):
    spec = _spec(
        BusinessStep(
            kind="agent", name="Draft", agent=plan_env.agent.name,
            department=plan_env.dept.slug, instruction="x",
        )
    )
    created = await create_business_run(test_session, spec, plan_env.user.id)
    await test_session.commit()
    before_events = (
        await test_session.execute(select(func.count()).select_from(OrgEvent))
    ).scalar_one()

    result = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    await test_session.commit()

    assert result["ok"] is False
    assert "approved" in result["reason"]
    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert parent.status == "new"
    assert parent.inputs["business_run"]["step_states"] == []
    assert parent.inputs["business_run"]["receipts"] == []
    child_count = (
        await test_session.execute(
            select(func.count()).select_from(SharedTask).where(
                SharedTask.org_id == plan_env.org.id
            )
        )
    ).scalar_one()
    assert child_count == 1
    after_events = (
        await test_session.execute(select(func.count()).select_from(OrgEvent))
    ).scalar_one()
    assert after_events == before_events


@pytest.mark.asyncio
async def test_cross_org_decision_mismatch_fails_closed(test_session, plan_env, second_org):
    spec = _spec(
        BusinessStep(
            kind="agent", name="Draft", agent=plan_env.agent.name,
            department=plan_env.dept.slug, instruction="x",
        )
    )
    created, decision = await _approved_run(test_session, plan_env, spec)
    decision.org_id = second_org.id
    await test_session.commit()

    result = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    assert result["ok"] is False
    assert "mismatch" in result["reason"]
    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert parent.status == "new"
    assert parent.inputs["business_run"]["step_states"] == []


@pytest.mark.asyncio
async def test_tampered_plan_hash_after_approval_fails_closed(test_session, plan_env):
    spec = _spec(
        BusinessStep(
            kind="agent", name="Draft", agent=plan_env.agent.name,
            department=plan_env.dept.slug, instruction="x",
        )
    )
    created, _decision = await _approved_run(test_session, plan_env, spec)
    parent = await test_session.get(SharedTask, created["run_task_id"])
    parent.inputs = {
        **parent.inputs,
        "business_run": {**parent.inputs["business_run"], "plan_hash": "0" * 64},
    }
    await test_session.commit()

    result = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    assert result["ok"] is False
    assert "hash" in result["reason"]
    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert parent.status == "new"
    assert parent.inputs["business_run"]["step_states"] == []


@pytest.mark.asyncio
async def test_run_stops_on_denied_side_effect_and_notifies_owner(
    test_session, plan_env, monkeypatch
):
    notifications = []

    async def _fake_deliver(org_id, text, **kwargs):
        notifications.append((org_id, text, kwargs))

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", _fake_deliver)
    monkeypatch.setattr(settings, "execution_approved_adapters", "")
    spec = _spec(
        BusinessStep(
            kind="business", name="Unapproved CRM write",
            adapter="crm_internal", action="add_activity",
            payload={"summary": "should not be written"},
        )
    )
    created, _decision = await _approved_run(test_session, plan_env, spec)

    result = await run_business_run(test_session, created["run_task_id"], plan_env.user.id)
    await test_session.commit()

    assert result["ok"] is False
    assert result["status"] == "blocked"
    assert result["steps_run"] == 0
    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert parent.status == "blocked"
    assert "blocked" in parent.blocked_reason
    receipts = parent.inputs["business_run"]["receipts"]
    assert len(receipts) == 1
    assert receipts[0]["status"] == "denied" and receipts[0]["ok"] is False
    assert len(notifications) == 1
    assert notifications[0][0] == plan_env.org.id
    assert notifications[0][2] == {"urgency": "blocker", "requires_ack": True}
    activity_count = (
        await test_session.execute(
            select(func.count()).select_from(InteractionEvent).where(
                InteractionEvent.org_id == plan_env.org.id
            )
        )
    ).scalar_one()
    assert activity_count == 0


# --- Slice 1: approved runs advance without another human click ---------------


def _agent_step(env, name: str = "Draft outreach") -> BusinessStep:
    return BusinessStep(
        kind="agent",
        name=name,
        agent=env.agent.name,
        department=env.dept.slug,
        instruction="Work the approved plan",
        expected_deliverable=f"{name} deliverable",
    )


async def _child(session, run_task_id: str):
    parent = await session.get(SharedTask, run_task_id)
    states = parent.inputs["business_run"]["step_states"]
    assert states and states[-1].get("task_id")
    return await session.get(SharedTask, states[-1]["task_id"])


@pytest.mark.asyncio
async def test_auto_advance_starts_approved_run(test_session, plan_env, monkeypatch):
    dispatched = []

    async def _fake_dispatch(task, org_id):
        dispatched.append(task.id)

    monkeypatch.setattr("aios.api.ocp._dispatch_task_if_agent", _fake_dispatch)
    created, _ = await _approved_run(test_session, plan_env, _spec(_agent_step(plan_env)))

    summary = await advance_ready_business_runs(test_session)

    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert summary["advanced"] == 1
    assert parent.status == "in_progress"
    assert len(parent.inputs["business_run"]["step_states"]) == 1
    assert len(dispatched) == 1


@pytest.mark.asyncio
async def test_auto_advance_waits_for_running_step(test_session, plan_env, monkeypatch):
    dispatched = []

    async def _fake_dispatch(task, org_id):
        dispatched.append(task.id)

    monkeypatch.setattr("aios.api.ocp._dispatch_task_if_agent", _fake_dispatch)
    created, _ = await _approved_run(test_session, plan_env, _spec(_agent_step(plan_env)))
    await advance_ready_business_runs(test_session)
    child = await _child(test_session, created["run_task_id"])
    child.status = "in_progress"
    await test_session.commit()

    summary = await advance_ready_business_runs(test_session)

    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert summary["advanced"] == 0
    assert len(parent.inputs["business_run"]["step_states"]) == 1
    assert len(dispatched) == 1


@pytest.mark.asyncio
async def test_auto_advance_chains_steps_and_completes_mission(
    test_session, plan_env, monkeypatch
):
    async def _fake_dispatch(task, org_id):
        return None

    monkeypatch.setattr("aios.api.ocp._dispatch_task_if_agent", _fake_dispatch)
    spec = _spec(_agent_step(plan_env, "Step one"), _agent_step(plan_env, "Step two"))
    created, _ = await _approved_run(test_session, plan_env, spec)

    await advance_ready_business_runs(test_session)
    first = await _child(test_session, created["run_task_id"])
    first.status = "review"
    await test_session.commit()

    await advance_ready_business_runs(test_session)
    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert len(parent.inputs["business_run"]["step_states"]) == 2
    second = await _child(test_session, created["run_task_id"])
    assert second.id != first.id
    second.status = "review"
    await test_session.commit()

    await advance_ready_business_runs(test_session)

    parent = await test_session.get(SharedTask, created["run_task_id"])
    mission_id = parent.inputs["business_run"]["mission_id"]
    from aios.governance.mission import Mission

    mission = await test_session.get(Mission, mission_id)
    assert parent.status == "review"
    assert mission.state == "completed"


@pytest.mark.asyncio
async def test_auto_advance_blocks_on_failed_step_once(
    test_session, plan_env, monkeypatch
):
    notifications = []

    async def _fake_deliver(org_id, text, **kwargs):
        notifications.append((org_id, text, kwargs))

    async def _fake_dispatch(task, org_id):
        return None

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", _fake_deliver)
    monkeypatch.setattr("aios.api.ocp._dispatch_task_if_agent", _fake_dispatch)
    created, _ = await _approved_run(test_session, plan_env, _spec(_agent_step(plan_env)))
    await advance_ready_business_runs(test_session)
    child = await _child(test_session, created["run_task_id"])
    child.status = "blocked"
    await test_session.commit()

    summary = await advance_ready_business_runs(test_session)
    await advance_ready_business_runs(test_session)

    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert summary["blocked"] == 1
    assert parent.status == "blocked"
    assert len(notifications) == 1
    assert notifications[0][2] == {"urgency": "blocker", "requires_ack": True}


@pytest.mark.asyncio
async def test_auto_advance_ignores_unapproved_run(test_session, plan_env):
    created = await create_business_run(
        test_session, _spec(_agent_step(plan_env)), plan_env.user.id
    )
    await test_session.commit()

    await advance_ready_business_runs(test_session)

    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert parent.status == "new"
    assert parent.inputs["business_run"]["step_states"] == []


@pytest.mark.asyncio
async def test_completed_run_fails_closed_when_business_step_receipt_missing(test_session, plan_env, monkeypatch, stub_crm_adapter):
    import aios.core.business_execution_service as svc_mod

    monkeypatch.setattr(settings, "execution_approved_adapters", "crm_internal")
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE", None)
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE_KIND", "unknown")
    spec = _spec(
        BusinessStep(
            kind="business",
            name="Log outreach",
            adapter="crm_internal",
            action="add_activity",
            payload={"summary": "{{goal.title}}", "notes": "hidden secret"},
        ),
        goal_id=plan_env.goal.id,
    )
    created, _decision = await _approved_run(test_session, plan_env, spec)
    first = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    await test_session.commit()
    assert first["ok"] is True

    parent = await test_session.get(SharedTask, created["run_task_id"])
    br = parent.inputs["business_run"]
    br["receipts"] = []
    await test_session.commit()

    second = await advance_business_run(test_session, created["run_task_id"], plan_env.user.id)
    await test_session.commit()
    assert second["ok"] is False
    assert "without ok receipts" in second["reason"]
