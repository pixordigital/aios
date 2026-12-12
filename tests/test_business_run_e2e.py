"""One human-coordinated run: goal -> plan -> decision -> dispatch -> receipt."""

import pytest
from sqlalchemy import select

from aios.config import settings
from aios.core import business_execution_service
from aios.api.business_runs import router as business_runs_router
from aios.core.business_run import BusinessRunSpec, plan_hash
from aios.core.crm_intelligence import InteractionEvent
from aios.core.goal_planner import plan_from_goal
from aios.db.backends.sqlalchemy_backend import SQLAlchemyBackend
from aios.db.models import Agent, Organization
from aios.governance.ocp import Department, DepartmentMember, OrgGoal, SharedTask
from aios.main import app


def _ensure_routes() -> None:
    # router.py inclusion is another agent's scope; register locally only when
    # the app has not been wired yet so this test can exercise the real API.
    if not any(getattr(r, "path", "") == "/api/business-runs" for r in app.routes):
        app.include_router(business_runs_router)


async def _events_for(db, org_id: str, key: str) -> list[InteractionEvent]:
    rows = (
        await db.execute(select(InteractionEvent).where(InteractionEvent.org_id == org_id))
    ).scalars().all()
    return [r for r in rows if (r.provenance or {}).get("idempotency_key") == key]


@pytest.fixture
async def run_rows(test_session, test_org, test_user):
    db = SQLAlchemyBackend(test_session)
    for slug, name, agent_name in (
        ("sales", "Sales", "run-sdr"),
        ("cs", "Customer Success", "run-cs"),
    ):
        dept = Department(org_id=test_org.id, slug=slug, name=name, is_active=True)
        test_session.add(dept)
        await test_session.flush()
        agent = Agent(org_id=test_org.id, name=agent_name, status="active")
        test_session.add(agent)
        await test_session.flush()
        test_session.add(
            DepartmentMember(
                org_id=test_org.id, department_id=dept.id, member_type="agent",
                agent_id=agent.id, is_active=True,
            )
        )
    goal = OrgGoal(
        org_id=test_org.id, title="Qualify inbound", description="Review supplied inbound records.",
        metric_name="qualified_leads", target=10, current=3, status="active",
    )
    test_session.add(goal)
    test_user.role = "owner"
    org = await db.get(Organization, test_org.id)
    org.extra_data = {**(org.extra_data or {}), "founder_user_id": test_user.id}
    await test_session.commit()
    await test_session.refresh(goal)
    return {"db": db, "goal": goal, "org": org, "user": test_user}


@pytest.mark.asyncio(loop_scope="function")
async def test_goal_to_run_e2e_with_receipt_and_replay(
    auth_client, run_rows, test_session, monkeypatch, stub_crm_adapter
):
    import aios.api.ocp as ocp_api

    _ensure_routes()
    db, goal, org, user = run_rows["db"], run_rows["goal"], run_rows["org"], run_rows["user"]

    dispatched: list[str] = []

    async def _fake_dispatch(child, org_id):
        dispatched.append(child.id)

    monkeypatch.setattr(ocp_api, "_dispatch_task_if_agent", _fake_dispatch)
    monkeypatch.setattr(settings, "execution_approved_adapters", "crm_internal", raising=False)
    monkeypatch.setattr(business_execution_service, "_IDEMPOTENCY_STORE", None)
    monkeypatch.setattr(business_execution_service, "_IDEMPOTENCY_STORE_KIND", "unknown")

    spec: BusinessRunSpec = await plan_from_goal(
        db, goal.id, user.id,
        safe_business_action={
            "adapter": "crm_internal",
            "action": "add_activity",
            "payload": {"summary": "Qualification run note", "source": "business_run_e2e", "org_id": str(org.id)},
        },
    )
    assert [s.kind for s in spec.steps] == ["agent", "agent", "business"]

    created = await auth_client.post("/api/business-runs", json=spec.model_dump(mode="json"))
    assert created.status_code == 200, created.text
    run_id = created.json()["run_task_id"]
    decision_id = created.json()["decision_id"]
    assert created.json()["plan_hash"] == plan_hash(spec)

    decided = await auth_client.post(
        f"/api/ocp/decisions/{decision_id}/decide", json={"approve": True}
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"

    run = await auth_client.post(f"/api/business-runs/{run_id}/run")
    assert run.status_code == 200, run.text
    assert run.json()["ok"] is True, run.json()

    all_tasks = (
        await db.execute(select(SharedTask).where(SharedTask.org_id == org.id))
    ).scalars().all()
    children = [t for t in all_tasks if (t.inputs or {}).get("business_run_id") == run_id]
    assert [c.id for c in children] == dispatched
    assert len(children) == 2
    assert all(c.status == "ready" for c in children)

    state = await auth_client.get(f"/api/business-runs/{run_id}")
    assert state.status_code == 200, state.text
    body = state.json()
    assert [s["status"] for s in body["step_states"]] == ["dispatched", "dispatched", "done"]
    assert len(body["receipts"]) == 1
    receipt = body["receipts"][0]
    assert receipt["adapter"] == "crm_internal"
    assert receipt["action"] == "add_activity"
    assert receipt["ok"] is True
    assert receipt["idempotency_key"].startswith(f"business-run:{run_id}:2:")

    events = await _events_for(db, org.id, receipt["idempotency_key"])
    assert len(events) == 1

    replay = await auth_client.post(f"/api/business-runs/{run_id}/run")
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "completed"
    after = await auth_client.get(f"/api/business-runs/{run_id}")
    assert after.json()["step_states"] == body["step_states"]
    assert after.json()["receipts"] == body["receipts"]
    again = (
        await db.execute(select(SharedTask).where(SharedTask.id.in_([c.id for c in children])))
    ).scalars().all()
    assert len(again) == 2
    assert len(await _events_for(db, org.id, receipt["idempotency_key"])) == 1
