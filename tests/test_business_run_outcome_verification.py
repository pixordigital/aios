"""Business-run completion checked against declared outcome criteria."""

from types import SimpleNamespace

import pytest

import aios.core.business_execution_service as svc_mod
import aios.core.mission_verifier as mission_verifier
from aios.config import settings
from aios.core.business_run import (
    BusinessRunSpec,
    BusinessStep,
    advance_business_run,
    create_business_run,
)
from aios.core.mission_verifier import Verdict, verify_business_run_outcome
from aios.governance.mission import Mission
from aios.governance.ocp import DecisionRecord, SharedTask, decide


@pytest.mark.asyncio
async def test_verify_business_run_outcome_no_criteria_passes():
    verdict = await verify_business_run_outcome(
        SimpleNamespace(success_criteria=[]),
        SimpleNamespace(expected_deliverable="", title="Run"),
        [],
    )
    assert verdict == Verdict(True, "no success criteria declared", "deterministic")


@pytest.mark.asyncio
@pytest.mark.parametrize("ok", [True, False])
async def test_verify_business_run_outcome_judges_declared_criteria_against_receipts(
    monkeypatch, ok
):
    calls = []

    async def _fake_judge(criteria, text):
        calls.append({"criteria": criteria, "text": text})
        return Verdict(ok, f"judge verdict ok={ok}", "judge")

    monkeypatch.setattr(mission_verifier, "judge", _fake_judge)
    mission = SimpleNamespace(success_criteria=["10 qualified calls recorded"])
    task = SimpleNamespace(
        expected_deliverable="qualified-call KPI evidence", title="Outreach run"
    )
    receipts = [
        {
            "index": 0,
            "adapter": "crm_internal",
            "action": "add_activity",
            "idempotency_key": "key",
            "status": "ok",
            "detail": "activity recorded",
            "ok": True,
            "payload": {"secret": "must-not-leak"},
        }
    ]

    verdict = await verify_business_run_outcome(mission, task, receipts)

    assert verdict == Verdict(ok, f"judge verdict ok={ok}", "judge")
    assert calls[0]["criteria"] == [
        "10 qualified calls recorded",
        "qualified-call KPI evidence",
    ]
    evidence = calls[0]["text"]
    assert "Title: Outreach run" in evidence
    assert (
        "step 0 crm_internal.add_activity: status=ok ok=True activity recorded"
        in evidence
    )
    assert "must-not-leak" not in evidence
    assert "idempotency_key" not in evidence


@pytest.fixture
async def run_env(test_org, test_user):
    return SimpleNamespace(org=test_org, user=test_user)


async def _approved_business_run(test_session, env) -> dict:
    spec = BusinessRunSpec(
        org_slug="test-org",
        title="KPI outcome run",
        steps=[
            BusinessStep(
                kind="business",
                name="Log outcome",
                adapter="crm_internal",
                action="add_activity",
                payload={"summary": "kpi check"},
            )
        ],
    )
    created = await create_business_run(test_session, spec, env.user.id)
    await test_session.commit()
    decision = await test_session.get(DecisionRecord, created["decision_id"])
    assert decision is not None
    decide(decision, approve=True, founder_id=env.user.id)
    await test_session.commit()
    return created


@pytest.mark.asyncio
async def test_business_run_completion_blocks_when_outcome_verification_fails(
    test_session, run_env, monkeypatch, stub_crm_adapter
):
    monkeypatch.setattr(settings, "execution_approved_adapters", "crm_internal")
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE", None)
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE_KIND", "unknown")

    async def _failed_verification(mission, task, receipts, **_kwargs):
        assert receipts, "verification runs on real adapter receipts"
        return Verdict(False, "declared KPI/outcome not met", "judge")

    monkeypatch.setattr(
        "aios.core.business_run.verify_business_run_outcome", _failed_verification
    )
    created = await _approved_business_run(test_session, run_env)

    result = await advance_business_run(
        test_session, created["run_task_id"], run_env.user.id
    )
    await test_session.commit()

    assert result["ok"] is False
    assert result["status"] == "blocked"
    assert "outcome verification failed" in result["reason"]
    assert "declared KPI/outcome not met" in result["reason"]

    parent = await test_session.get(SharedTask, created["run_task_id"])
    assert parent is not None
    assert parent.status != "review"
    mission_id = parent.inputs["business_run"].get("mission_id") or created.get(
        "mission_id"
    )
    if not mission_id:
        run_task = await test_session.get(SharedTask, created["run_task_id"])
        assert run_task is not None
        mission_id = run_task.mission_id
    mission = await test_session.get(Mission, mission_id)
    assert mission is not None
    assert mission.state != "completed"
    assert not any(
        isinstance(ev, dict) and ev.get("kind") == "business_run"
        for ev in (mission.outcome_evidence or [])
    )


def test_plan_hash_backwards_compatible_without_success_criteria():
    from aios.core.business_run import plan_hash

    base = BusinessRunSpec(
        org_slug="test-org",
        title="Hash run",
        steps=[
            BusinessStep(
                kind="business", name="x", adapter="crm_internal", action="add_activity"
            )
        ],
    )
    assert plan_hash(base) == plan_hash(base.model_copy(update={"success_criteria": []}))
    assert plan_hash(base) != plan_hash(
        base.model_copy(update={"success_criteria": ["kpi met"]})
    )


@pytest.mark.asyncio
async def test_run_level_success_criteria_passed_to_verification(test_session, run_env, monkeypatch, stub_crm_adapter):
    monkeypatch.setattr(settings, "execution_approved_adapters", "crm_internal")
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE", None)
    monkeypatch.setattr(svc_mod, "_IDEMPOTENCY_STORE_KIND", "unknown")

    seen = {}

    async def _capture(mission, task, receipts, *, criteria=None, extra_evidence=None):
        seen["criteria"] = criteria
        seen["extra_evidence"] = extra_evidence
        seen["receipts"] = receipts
        return Verdict(True, "ok", "judge")

    monkeypatch.setattr("aios.core.business_run.verify_business_run_outcome", _capture)

    created = await create_business_run(
        test_session,
        BusinessRunSpec(
            org_slug="test-org",
            title="KPI outcome run",
            success_criteria=["10 qualified calls recorded", "0 invalid contacts"],
            steps=[
                BusinessStep(
                    kind="business",
                    name="Log outcome",
                    adapter="crm_internal",
                    action="add_activity",
                    payload={"summary": "kpi check"},
                )
            ],
        ),
        run_env.user.id,
    )
    await test_session.commit()
    decision = await test_session.get(DecisionRecord, created["decision_id"])
    assert decision is not None
    decide(decision, approve=True, founder_id=run_env.user.id)
    await test_session.commit()

    result = await advance_business_run(test_session, created["run_task_id"], run_env.user.id)
    await test_session.commit()

    assert result["ok"] is True, result
    assert seen["criteria"] == ["10 qualified calls recorded", "0 invalid contacts"]
    assert seen["receipts"], "verification runs on real adapter receipts"
    assert isinstance(seen["extra_evidence"], list)
