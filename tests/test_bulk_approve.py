"""Batch approval: per-id results; per-action gates unchanged."""

from aios.db.models import PendingAction as DBAction


async def _mk_pending(session, org_id: str, **extra):
    row = DBAction(
        org_id=org_id,
        agent_id=None,
        conversation_id=None,
        tool_name="send_email",
        tool_args={"to": ["a@example.com"]},
        status="pending",
        requester="someone-else",
        **extra,
    )
    session.add(row)
    await session.flush()
    return row


async def test_bulk_approve_partial_success(auth_client, test_db_session, test_org):
    a = await _mk_pending(test_db_session, test_org.id)
    b = await _mk_pending(test_db_session, test_org.id)
    await test_db_session.commit()

    resp = await auth_client.post(
        "/api/approvals/bulk-approve",
        json={"action_ids": [a.id, b.id, "missing-id"]},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["approved"] == 2
    by_id = {r["id"]: r for r in data["results"]}
    assert by_id[a.id]["ok"] is True
    assert by_id[b.id]["ok"] is True
    assert by_id["missing-id"]["ok"] is False

    await test_db_session.refresh(a)
    await test_db_session.refresh(b)
    assert a.status == "approved"
    assert b.status == "approved"


async def test_bulk_approve_blocks_self_approval(auth_client, test_db_session, test_org, test_user):
    row = await _mk_pending(test_db_session, test_org.id)
    row.tool_args = {"to": ["a@example.com"], "requested_by": test_user.id}
    await test_db_session.commit()

    resp = await auth_client.post("/api/approvals/bulk-approve", json={"action_ids": [row.id]})
    data = resp.json()
    assert data["approved"] == 0
    r = data["results"][0]
    assert r["ok"] is False
    assert r["status"] == 403
