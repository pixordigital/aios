"""B4 — canonical approval contract: governance fields, fingerprint, expiry."""

from datetime import datetime, timedelta, timezone

import pytest

from aios.core.approval_evidence import approval_proof_matches, verify_and_consume_approval
from aios.governance.approval_service import (
    DEFAULT_APPROVAL_TTL_SECONDS,
    assess_action,
    create_approval_request,
    decide_approval,
)


async def _create(db, *, org_id="org-1", mission_id="", task_id="", tool_name="send_email", action=None, args=None, **kwargs):
    return await create_approval_request(
        db,
        org_id=org_id,
        mission_id=mission_id,
        task_id=task_id,
        tool_name=tool_name,
        action=action or tool_name,
        args=args or {},
        **kwargs,
    )


@pytest.mark.asyncio
async def test_create_approval_request_stamps_canonical_contract(test_db_session):
    row = await _create(
        test_db_session,
        org_id="org-1",
        mission_id="mission-1",
        task_id="task-1",
        agent_id="agent-1",
        requester_user_id="human-1",
        tool_name="send_email",
        args={"to": "5511999999999"},
        context={"source": "mission_task"},
        requested_permissions=["crm_write"],
        budget_impact=12.5,
        authority="founder",
    )

    assert row.status == "pending"
    assert row.mission_id == "mission-1"
    assert row.task_id == "task-1"
    assert row.risk == "high"  # send_email -> external commitment
    assert row.action_fingerprint
    assert row.context == {"source": "mission_task"}
    assert row.requested_permissions == ["crm_write"]
    assert row.budget_impact == 12.5
    assert row.authority == "founder"
    assert row.decision == "pending"
    assert row.expires_at is not None
    # Canonical approvals always carry a TTL window.
    assert (row.expires_at - row.created_at).total_seconds() > 0
    assert DEFAULT_APPROVAL_TTL_SECONDS > 0


@pytest.mark.asyncio
async def test_assess_action_ports_hitl_policy(test_db_session):
    external = await _create(test_db_session, org_id="org-1", tool_name="send_email", args={"to": "a@b.com"})
    assert external.risk == "high"
    assert external.evidence["requires_approval"] is True

    assess = assess_action(tool_name="send_email", args={"to": "a@b.com"})
    assert assess["requires_approval"] is True
    assert assess["risk"] == "high"
    assert assess["action_class"] == "external_commitment"

    read = assess_action(tool_name="calculator", args={"expr": "1+1"})
    assert read["requires_approval"] is False
    assert read["risk"] == "low"


@pytest.mark.asyncio
async def test_expired_approval_cannot_authorize(test_db_session):
    row = await _create(test_db_session, org_id="org-1", tool_name="send_email", args={"to": "x"}, ttl_seconds=-10)
    decided = await decide_approval(
        test_db_session, action_id=row.id, org_id="org-1", decision="approved", decided_by="human-1"
    )
    assert decided.status == "approved"

    res = await verify_and_consume_approval(
        test_db_session,
        org_id="org-1",
        approval_action_id=row.id,
        expected_tool_name="send_email",
    )
    assert res.ok is False
    assert res.details["reason"] == "expired"


@pytest.mark.asyncio
async def test_modified_operation_fingerprint_rejected(test_db_session):
    row = await _create(test_db_session, org_id="org-1", tool_name="send_email", args={"to": "x"})
    decided = await decide_approval(
        test_db_session, action_id=row.id, org_id="org-1", decision="approved", decided_by="human-1"
    )

    res = await verify_and_consume_approval(
        test_db_session,
        org_id="org-1",
        approval_action_id=row.id,
        expected_tool_name="send_email",
        proof_args={"to": "mallory@evil.example"},
    )
    assert res.ok is False
    assert res.details["reason"] == "fingerprint_mismatch"


@pytest.mark.asyncio
async def test_approved_mission_scoped_proof_accepts_only_same_mission(test_db_session):
    row = await _create(test_db_session, org_id="org-1", mission_id="mission-1", tool_name="crm_update_deal", args={"deal_id": "d1"})
    decided = await decide_approval(
        test_db_session, action_id=row.id, org_id="org-1", decision="approved", decided_by="human-1"
    )
    res = await verify_and_consume_approval(
        test_db_session,
        org_id="org-1",
        approval_action_id=row.id,
        expected_tool_name="crm_update_deal",
        args_match=lambda stored: isinstance(stored, dict) and stored.get("deal_id") == "d1",
        proof_args={"deal_id": "d1"},
    )
    assert res.ok is True
    assert res.proof is not None
    assert approval_proof_matches(
        res.proof, org_id="org-1", tool_name="crm_update_deal", args={"deal_id": "d1"}, mission_id="mission-1"
    )
    assert not approval_proof_matches(
        res.proof, org_id="org-1", tool_name="crm_update_deal", args={"deal_id": "d1"}, mission_id="mission-2"
    )
