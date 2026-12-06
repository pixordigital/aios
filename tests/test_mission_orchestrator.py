"""Mission orchestrator: dependency dispatch, leases and bounded replanning."""

import pytest
from datetime import date

from aios.core.mission_orchestrator import (
    MissionOrchestrator,
    claim_mission_lease,
    dispatch_ready_tasks,
    collect_results,
    bounded_replan,
    invalidate_mission_task,
    release_mission_lease,
)
from aios.db.models import Agent, PendingAction, UsageAttribution
from aios.governance.mission import (
    MissionSpec,
    MissionTaskSpec,
    awalk_mission_to,
    create_mission,
    load_mission_tasks,
)
from aios.governance.ocp import SharedTask


def _spec(**overrides) -> MissionSpec:
    base = {
        "org_slug": "test-org",
        "title": "Follow up",
        "objective": "Follow up every lead",
        "tasks": [
            MissionTaskSpec(key="prepare", name="Prepare", agent="worker"),
            MissionTaskSpec(
                key="send", name="Send", agent="worker", depends_on=["prepare"]
            ),
        ],
    }
    base.update(overrides)
    return MissionSpec(**base)


async def _executing_mission(session, org, user):
    mission = await create_mission(session, _spec(), user.id, org_id=org.id)
    await awalk_mission_to(mission, "awaiting_approval", db=session)
    await awalk_mission_to(mission, "approved", db=session)
    await awalk_mission_to(mission, "executing", db=session)
    await session.commit()
    return mission


@pytest.mark.asyncio
async def test_dispatch_waits_for_dependencies(test_session, test_org, test_user, monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr("aios.tasks.queue.enqueue_task", _noop)
    test_session.add(Agent(org_id=test_org.id, name="worker", status="active"))
    await test_session.commit()
    mission = await _executing_mission(test_session, test_org, test_user)

    dispatched = await dispatch_ready_tasks(test_session, mission, test_user.id)
    await test_session.commit()
    assert dispatched == ["prepare"]
    tasks = {t.task_key: t for t in await load_mission_tasks(test_session, mission.id)}
    assert tasks["prepare"].shared_task_id
    assert tasks["send"].shared_task_id is None

    shared = await test_session.get(SharedTask, tasks["prepare"].shared_task_id)
    shared.status = "completed"
    shared.inputs = {**(shared.inputs or {}), "ocp_last_run": {"status": "review"}}
    await collect_results(test_session, mission)
    await test_session.commit()
    tasks = {t.task_key: t for t in await load_mission_tasks(test_session, mission.id)}
    assert tasks["prepare"].status == "completed"

    dispatched = await dispatch_ready_tasks(test_session, mission, test_user.id)
    await test_session.commit()
    assert dispatched == ["send"]


@pytest.mark.asyncio
async def test_lease_is_exclusive_and_recoverable(test_session, test_org, test_user):
    mission = await create_mission(test_session, _spec(), test_user.id, org_id=test_org.id)
    await test_session.commit()

    assert await claim_mission_lease(test_session, mission.id, "worker-a")
    assert not await claim_mission_lease(test_session, mission.id, "worker-b")
    await release_mission_lease(test_session, mission.id, "worker-b")
    assert not await claim_mission_lease(test_session, mission.id, "worker-b")
    await release_mission_lease(test_session, mission.id, "worker-a")
    assert await claim_mission_lease(test_session, mission.id, "worker-b")


@pytest.mark.asyncio
async def test_replan_that_grows_scope_needs_approval(test_session, test_org, test_user):
    mission = await create_mission(test_session, _spec(), test_user.id, org_id=test_org.id)
    await test_session.commit()

    result = await bounded_replan(
        test_session,
        mission,
        [
            MissionTaskSpec(key="prepare", name="Prepare", agent="worker"),
            MissionTaskSpec(key="send", name="Send", agent="worker", depends_on=["prepare"]),
            MissionTaskSpec(key="extra", name="New scope", agent="worker"),
        ],
        actor_id=test_user.id,
    )
    await test_session.commit()

    assert result["requires_approval"] is True
    approval = await test_session.get(PendingAction, result["approval_id"])
    assert approval is not None and approval.status == "pending"
    assert approval.tool_name == "mission.replan"
    tasks = await load_mission_tasks(test_session, mission.id)
    assert {t.task_key for t in tasks} == {"prepare", "send"}


@pytest.mark.asyncio
async def test_invalidate_mission_task_resets_transitive_dependents(test_session, test_org, test_user):
    mission = await create_mission(
        test_session,
        MissionSpec(
            org_slug="test-org",
            objective="Chain",
            tasks=[
                MissionTaskSpec(key="a", name="A", agent="worker"),
                MissionTaskSpec(key="b", name="B", agent="worker", depends_on=["a"]),
                MissionTaskSpec(key="c", name="C", agent="worker", depends_on=["b"]),
            ],
        ),
        test_user.id,
        org_id=test_org.id,
    )
    tasks = {t.task_key: t for t in await load_mission_tasks(test_session, mission.id)}
    tasks["a"].status = "completed"
    tasks["b"].status = "dispatched"
    tasks["b"].shared_task_id = "shared-b"
    tasks["c"].status = "pending"
    await test_session.commit()

    invalidated = await invalidate_mission_task(
        test_session, mission, "a", reason="stage artifact version changed"
    )
    await test_session.commit()

    tasks = {t.task_key: t for t in await load_mission_tasks(test_session, mission.id)}
    assert invalidated == ["b", "c"]
    assert tasks["a"].status == "completed"
    assert tasks["b"].status == "pending"
    assert tasks["b"].shared_task_id is None
    assert tasks["c"].status == "pending"


@pytest.mark.asyncio
async def test_invalidate_mission_task_unknown_key_returns_empty(test_session, test_org, test_user):
    mission = await create_mission(
        test_session,
        _spec(),
        test_user.id,
        org_id=test_org.id,
    )
    await test_session.commit()
    assert await invalidate_mission_task(test_session, mission, "nope") == []


@pytest.mark.asyncio
async def test_mission_completion_emits_success_kpi(test_session, test_org, test_user, monkeypatch):
    emitted = {}

    def _fake_outcome(*, mission_id, org_id, outcome, success, **kwargs):
        emitted["outcome"] = (outcome, success)
        return None

    monkeypatch.setattr("aios.core.mission_orchestrator.record_mission_outcome", _fake_outcome)
    monkeypatch.setattr("aios.core.mission_orchestrator.record_mission_cost", lambda **kwargs: None)
    monkeypatch.setattr("aios.core.mission_orchestrator.record_mission_exception", lambda **kwargs: None)

    mission = await create_mission(
        test_session,
        MissionSpec(org_slug="test-org", objective="Chain", tasks=[MissionTaskSpec(key="a", name="A", agent="worker")]),
        test_user.id,
        org_id=test_org.id,
    )
    await awalk_mission_to(mission, "executing", db=test_session)
    tasks = {t.task_key: t for t in await load_mission_tasks(test_session, mission.id)}
    tasks["a"].status = "completed"
    await test_session.commit()

    orchestrator = MissionOrchestrator(test_session, mission)
    result = await orchestrator.evaluate_outcome()
    await test_session.commit()

    assert result["ok"] is True
    assert result["state"] == "completed"
    assert emitted["outcome"] == ("completed", 1.0)


@pytest.mark.asyncio
async def test_mission_failure_emits_outcome_kpi(test_session, test_org, test_user, monkeypatch):
    emitted = {}

    def _fake_outcome(*, mission_id, org_id, outcome, success, **kwargs):
        emitted["outcome"] = (outcome, success)
        return None

    monkeypatch.setattr("aios.core.mission_orchestrator.record_mission_outcome", _fake_outcome)
    monkeypatch.setattr("aios.core.mission_orchestrator.record_mission_cost", lambda **kwargs: None)
    monkeypatch.setattr("aios.core.mission_orchestrator.record_mission_exception", lambda **kwargs: None)

    mission = await create_mission(
        test_session,
        MissionSpec(org_slug="test-org", objective="Chain", tasks=[MissionTaskSpec(key="a", name="A", agent="worker")]),
        test_user.id,
        org_id=test_org.id,
    )
    await awalk_mission_to(mission, "executing", db=test_session)
    tasks = {t.task_key: t for t in await load_mission_tasks(test_session, mission.id)}
    tasks["a"].status = "failed"
    await test_session.commit()

    orchestrator = MissionOrchestrator(test_session, mission)
    result = await orchestrator.evaluate_outcome()
    await test_session.commit()

    assert result["ok"] is False
    assert result["failed"] == 1
    assert emitted["outcome"] == ("failed", 0.0)


@pytest.mark.asyncio
async def test_budget_blocks_on_attributed_cost(test_session, test_org, test_user):
    mission = await create_mission(
        test_session, _spec(budget=0.5), test_user.id, org_id=test_org.id
    )
    await test_session.commit()
    test_session.add(
        UsageAttribution(
            org_id=test_org.id,
            date=date.today().isoformat(),
            cost_usd=0.75,
            attribution={"mission_id": mission.id},
        )
    )
    await test_session.commit()

    orchestrator = MissionOrchestrator(test_session, mission)
    result = await orchestrator.evaluate()
    await test_session.commit()
    await test_session.refresh(mission)

    assert result["ok"] is False
    assert result["blocked"] == "budget"
    assert mission.state == "blocked"
    assert mission.extra_data["spent"] == 0.75


@pytest.mark.asyncio
async def test_budget_ignores_other_missions(test_session, test_org, test_user):
    mission = await create_mission(
        test_session, _spec(budget=1.0), test_user.id, org_id=test_org.id
    )
    other = await create_mission(
        test_session, _spec(title="Other"), test_user.id, org_id=test_org.id
    )
    await test_session.commit()
    test_session.add_all(
        [
            UsageAttribution(
                org_id=test_org.id,
                date=date.today().isoformat(),
                cost_usd=0.2,
                attribution={"mission_id": mission.id},
            ),
            UsageAttribution(
                org_id=test_org.id,
                date=date.today().isoformat(),
                cost_usd=5.0,
                attribution={"mission_id": other.id},
            ),
        ]
    )
    await test_session.commit()

    orchestrator = MissionOrchestrator(test_session, mission)
    result = await orchestrator.evaluate()
    await test_session.commit()
    await test_session.refresh(mission)

    assert result["ok"] is True
    assert mission.extra_data["spent"] == 0.2
