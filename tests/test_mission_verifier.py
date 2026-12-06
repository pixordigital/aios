"""Deliverable verification gate: deterministic checks, judge, retry cap."""

import pytest
from sqlalchemy import select

from aios.core.mission_orchestrator import collect_results
from aios.core.mission_verifier import (
    ATTEMPT_CAP,
    Verdict,
    deterministic_verdict,
    judge,
)
from aios.governance.mission import (
    MissionEvent,
    MissionSpec,
    MissionTaskSpec,
    awalk_mission_to,
    create_mission,
    load_mission_tasks,
)
from aios.governance.ocp import SharedTask


def _spec(criteria=None) -> MissionSpec:
    return MissionSpec(
        org_slug="test-org",
        title="Draft pricing",
        objective="Draft the pricing page",
        success_criteria=list(criteria or []),
        tasks=[
            MissionTaskSpec(
                key="draft",
                name="Draft",
                agent="worker",
                expected_deliverable="pricing draft",
            )
        ],
    )


async def _review_task(session, org, user, *, attempt=1, output="Starter 99, Growth 299"):
    mission = await create_mission(
        session, _spec(["pricing draft with two tiers"]), user.id, org_id=org.id
    )
    await awalk_mission_to(mission, "awaiting_approval", db=session)
    await awalk_mission_to(mission, "approved", db=session)
    await awalk_mission_to(mission, "executing", db=session)
    task = (await load_mission_tasks(session, mission.id))[0]
    shared = SharedTask(
        org_id=org.id,
        mission_id=mission.id,
        title="Draft",
        status="review",
        owner_type="agent",
        inputs={"ocp_last_run": {"status": "review", "output": output}},
    )
    session.add(shared)
    await session.flush()
    task.shared_task_id = shared.id
    task.status = "dispatched"
    task.attempt = attempt
    await session.commit()
    return mission, task, shared


def _patch_verdict(monkeypatch, verdict: Verdict):
    async def _fake(*args, **kwargs):
        return verdict

    monkeypatch.setattr("aios.core.mission_orchestrator.verify_deliverable", _fake)


def _patch_dispatch(monkeypatch):
    calls = []

    async def _fake(task, org_id):
        calls.append(task.id)

    monkeypatch.setattr("aios.api.ocp._dispatch_task_if_agent", _fake)
    return calls


def test_deterministic_verdict_checks():
    assert deterministic_verdict([], "").ok is False
    assert deterministic_verdict([], "x" * 30) == Verdict(
        True, "no success criteria declared", "deterministic"
    )
    assert deterministic_verdict(["two tiers"], "x" * 30) is None
    assert deterministic_verdict(["two tiers"], "Error: tool blew up").ok is False


@pytest.mark.asyncio
async def test_judge_parses_strict_json(monkeypatch):
    class _Provider:
        async def chat_retry(self, **kwargs):
            return {"content": '{"pass": false, "reason": "no second tier"}'}

    monkeypatch.setattr(
        "aios.core.mission_verifier.get_provider", lambda model: _Provider()
    )
    verdict = await judge(["two tiers"], "Starter 99")
    assert verdict == Verdict(False, "no second tier", "judge")


@pytest.mark.asyncio
async def test_judge_failure_fails_closed(monkeypatch):
    class _Provider:
        async def chat_retry(self, **kwargs):
            raise RuntimeError("provider down")

    monkeypatch.setattr(
        "aios.core.mission_verifier.get_provider", lambda model: _Provider()
    )
    verdict = await judge(["two tiers"], "Starter 99")
    assert verdict.ok is False
    assert verdict.source == "judge"


@pytest.mark.asyncio
async def test_verified_deliverable_completes_task(
    test_session, test_org, test_user, monkeypatch
):
    mission, task, shared = await _review_task(test_session, test_org, test_user)
    _patch_verdict(monkeypatch, Verdict(True, "two tiers present", "judge"))

    counts = await collect_results(test_session, mission)
    await test_session.commit()

    await test_session.refresh(task)
    assert counts["completed"] == 1
    assert task.status == "completed"
    assert task.outcome_evidence["verification"]["ok"] is True
    assert shared.status == "review"


@pytest.mark.asyncio
async def test_failed_verdict_retries_with_feedback(
    test_session, test_org, test_user, monkeypatch
):
    mission, task, shared = await _review_task(test_session, test_org, test_user)
    _patch_verdict(monkeypatch, Verdict(False, "second tier missing", "judge"))
    dispatched = _patch_dispatch(monkeypatch)

    counts = await collect_results(test_session, mission)
    await test_session.commit()

    await test_session.refresh(task)
    await test_session.refresh(shared)
    assert counts["active"] == 1
    assert task.status == "dispatched"
    assert task.attempt == 2
    assert shared.status == "ready"
    assert shared.inputs["verification_feedback"]["reason"] == "second tier missing"
    assert dispatched == [shared.id]
    events = (
        await test_session.execute(
            select(MissionEvent).where(
                MissionEvent.mission_id == mission.id,
                MissionEvent.event_type == "mission.task_verification_failed",
            )
        )
    ).scalars().all()
    assert len(events) == 1


@pytest.mark.asyncio
async def test_verdict_cap_blocks_task_and_notifies_once(
    test_session, test_org, test_user, monkeypatch
):
    mission, task, shared = await _review_task(
        test_session, test_org, test_user, attempt=ATTEMPT_CAP
    )
    _patch_verdict(monkeypatch, Verdict(False, "second tier missing", "judge"))
    _patch_dispatch(monkeypatch)
    notifications = []

    async def _fake_deliver(org_id, text, **kwargs):
        notifications.append((org_id, text, kwargs))

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", _fake_deliver)

    counts = await collect_results(test_session, mission)
    await test_session.commit()

    await test_session.refresh(task)
    await test_session.refresh(shared)
    assert counts["blocked"] == 1
    assert task.status == "blocked"
    assert "verification failed" in task.outcome_evidence["blocked_reason"]
    assert shared.status == "blocked"
    assert len(notifications) == 1
    assert notifications[0][2] == {"urgency": "blocker", "requires_ack": True}
