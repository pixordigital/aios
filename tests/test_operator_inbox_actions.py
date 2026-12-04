"""Operator inbox approval/reject actions reuse approvals guards."""

import pytest

from aios.db.models import PendingAction


async def _seed_action(test_session, org_id, action_id, *, tool_args=None, status="pending"):
    row = PendingAction(
        id=action_id, org_id=org_id, agent_id="agent-x", tool_name="crm_update_deal",
        tool_args=tool_args or {}, context_summary="ctx", status=status,
    )
    test_session.add(row)
    await test_session.commit()
    await test_session.refresh(row)
    return row


@pytest.mark.asyncio(loop_scope="function")
async def test_inbox_approve_and_reject_non_self(auth_client, test_org, test_user, test_session):
    test_user.role = "owner"
    await test_session.commit()
    approve = await _seed_action(test_session, test_org.id, "inbox-approve",
                                 tool_args={"_requested_by": "another-human"})
    reject = await _seed_action(test_session, test_org.id, "inbox-reject",
                                tool_args={"_requested_by": "another-human"})

    ok = await auth_client.post(f"/api/operator-inbox/approvals/{approve.id}/approve")
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"status": "approved", "action_id": approve.id}
    no = await auth_client.post(f"/api/operator-inbox/approvals/{reject.id}/reject")
    assert no.status_code == 200, no.text
    assert no.json() == {"status": "rejected", "action_id": reject.id}

    await test_session.refresh(approve)
    await test_session.refresh(reject)
    # crm_update_deal is a replay tool: approving it executes it once and
    # consumes the action row (status=consumed), by design.
    assert approve.status == "consumed"
    assert reject.status == "rejected"


@pytest.mark.asyncio(loop_scope="function")
async def test_inbox_blocks_self_approval(auth_client, test_org, test_user, test_session):
    test_user.role = "owner"
    await test_session.commit()
    row = await _seed_action(test_session, test_org.id, "inbox-self",
                             tool_args={"requested_by": test_user.id})
    for verb in ("approve", "reject"):
        r = await auth_client.post(f"/api/operator-inbox/approvals/{row.id}/{verb}")
        assert r.status_code == 403, r.text
    await test_session.refresh(row)
    assert row.status == "pending"


@pytest.mark.asyncio(loop_scope="function")
async def test_inbox_blocks_foreign_org_action(auth_client, second_org, test_user, test_session):
    test_user.role = "owner"
    await test_session.commit()
    row = await _seed_action(test_session, second_org.id, "inbox-foreign",
                             tool_args={"_requested_by": "another-human"})
    r = await auth_client.post(f"/api/operator-inbox/approvals/{row.id}/approve")
    assert r.status_code == 404, r.text
    await test_session.refresh(row)
    assert row.status == "pending"


@pytest.mark.asyncio(loop_scope="function")
async def test_inbox_get_exposes_action_links_for_pending_only(auth_client, test_org, test_session):
    pending = await _seed_action(test_session, test_org.id, "inbox-pending")
    await _seed_action(test_session, test_org.id, "inbox-decided", status="approved")

    r = await auth_client.get("/api/operator-inbox")
    assert r.status_code == 200, r.text
    body = r.json()
    items = {a["id"]: a for a in body["pending_actions"]}
    assert set(items) == {pending.id}
    assert items[pending.id]["actions"] == {
        "approve": f"/api/operator-inbox/approvals/{pending.id}/approve",
        "reject": f"/api/operator-inbox/approvals/{pending.id}/reject",
    }
    assert "inbox-decided" not in r.text
    assert "tool_args" not in r.text
