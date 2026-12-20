"""GET /api/operator-inbox — org-scoped, read-only aggregation."""

from datetime import datetime, timedelta, timezone

import pytest
from aios.db.models import DeadLetter, OwnerNotification, PendingAction
from aios.governance.ocp import DecisionRecord, SharedTask

SECRET = "SUPER_SECRET_TOOL_ARGS_DO_NOT_LEAK"


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).replace(tzinfo=None)


@pytest.fixture
async def inbox_rows(test_session, test_org, second_org):
    own = test_org.id
    foreign = second_org.id
    actions = [
        PendingAction(
            id=f"own-action-{i}", org_id=own, tool_name=f"tool_{i}",
            tool_args={"secret": SECRET}, context_summary=f"ctx_{i}",
            status="pending", created_at=_ago(4 - i),
        )
        for i in range(1, 4)
    ]
    blocked = SharedTask(
        id="own-task", org_id=own, title="Blocked", objective="Need input",
        status="blocked", owner_id="owner-1",
    )
    notified = OwnerNotification(
        id="own-notif", org_id=own, channel_type="slack", target="ops",
        body="x" * 400, urgency="high", acked_at=None,
    )
    dead = DeadLetter(
        id="own-dead", org_id=own, channel_type="email", direction="inbound",
        job_name="ingest", error="boom" * 200, status="failed",
    )
    decision = DecisionRecord(
        id="own-decision", org_id=own, title="Pending decision",
        change_type="new_tool", status="proposed", level=2,
    )
    rows = actions + [blocked, notified, dead, decision]

    rows += [
        PendingAction(id="foreign-action", org_id=foreign, tool_name="foreign",
                      tool_args={}, status="pending"),
        SharedTask(id="foreign-task", org_id=foreign, title="Foreign", status="blocked"),
        OwnerNotification(id="foreign-notif", org_id=foreign, channel_type="slack",
                          target="ops", body="foreign"),
        DeadLetter(id="foreign-dead", org_id=foreign, channel_type="email",
                   direction="inbound", job_name="foreign_job", error="bad"),
        DecisionRecord(id="foreign-decision", org_id=foreign, title="Foreign decision",
                       status="proposed"),
    ]
    # Rows excluded by status must not appear either.
    rows += [
        PendingAction(id="approved-action", org_id=own, tool_name="approved",
                      tool_args={}, status="approved"),
        SharedTask(id="open-task", org_id=own, title="Open", status="new"),
        OwnerNotification(id="acked-notif", org_id=own, channel_type="slack",
                          target="ops", body="acked", acked_at=_ago(1)),
        DecisionRecord(id="approved-decision", org_id=own, title="Decided",
                       status="approved"),
        DeadLetter(id="retried-dead", org_id=own, channel_type="email",
                   direction="inbound", job_name="old_job", error="old",
                   status="retried"),
        DeadLetter(id="resolved-dead", org_id=own, channel_type="email",
                   direction="inbound", job_name="old_job", error="old",
                   status="resolved"),
    ]
    test_session.add_all(rows)
    await test_session.commit()
    return {"own": own, "foreign": foreign}


@pytest.mark.asyncio
async def test_operator_inbox_org_scope_and_sections(auth_client, inbox_rows):
    r = await auth_client.get("/api/operator-inbox")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {
        "generated_at", "counts", "pending_actions", "blocked_tasks",
        "owner_notifications", "dead_letters", "decisions",
    }
    assert body["counts"] == {
        "pending_actions": 3,
        "blocked_tasks": 1,
        "owner_notifications": 1,
        "dead_letters": 1,
        "decisions": 1,
    }
    assert {a["id"] for a in body["pending_actions"]} == {
        "own-action-1", "own-action-2", "own-action-3",
    }
    assert [t["id"] for t in body["blocked_tasks"]] == ["own-task"]
    assert [n["id"] for n in body["owner_notifications"]] == ["own-notif"]
    assert [d["id"] for d in body["dead_letters"]] == ["own-dead"]
    assert [d["id"] for d in body["decisions"]] == ["own-decision"]

    for key in ("pending_actions", "blocked_tasks", "owner_notifications",
                "dead_letters", "decisions"):
        assert "foreign" not in str(body[key]).lower()

    notif = body["owner_notifications"][0]
    assert len(notif["body"]) == 300
    assert notif["deadline_at"] is None
    dead = body["dead_letters"][0]
    assert dead["status"] == "failed"
    assert "resolved" not in dead
    assert len(dead["error"]) == 300


@pytest.mark.asyncio
async def test_operator_inbox_limit_bounded(auth_client, inbox_rows):
    r = await auth_client.get("/api/operator-inbox", params={"limit": 2})
    assert r.status_code == 200
    body = r.json()
    assert [a["id"] for a in body["pending_actions"]] == [
        "own-action-3", "own-action-2",
    ]  # newest first
    assert all(v <= 2 for v in body["counts"].values())
    assert body["counts"]["pending_actions"] == 2

    for bad in (0, 101):
        bad_r = await auth_client.get("/api/operator-inbox", params={"limit": bad})
        assert bad_r.status_code == 422


@pytest.mark.asyncio
async def test_operator_inbox_allows_non_admin(auth_client, inbox_rows, test_user, test_session):
    test_user.role = "member"
    await test_session.commit()
    r = await auth_client.get("/api/operator-inbox")
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_operator_inbox_never_exposes_tool_args(auth_client, inbox_rows):
    r = await auth_client.get("/api/operator-inbox")
    assert r.status_code == 200
    raw = r.text
    assert "tool_args" not in raw
    assert SECRET not in raw


@pytest.mark.asyncio
async def test_operator_inbox_pending_actions_include_governance_depth(auth_client, test_session, test_org):
    from aios.db.models import PendingAction

    test_session.add(
        PendingAction(
            id="depth-action-1", org_id=test_org.id, tool_name="send_email",
            tool_args={"to": "a@b.com"}, status="pending", risk="high",
            budget_impact=12.5, action_fingerprint="fp-depth-1",
        )
    )
    await test_session.commit()

    r = await auth_client.get("/api/operator-inbox")
    assert r.status_code == 200
    body = r.json()
    action = next(a for a in body["pending_actions"] if a["id"] == "depth-action-1")
    assert action["risk"] == "high"
    assert action["budget_impact"] == 12.5
    assert action["action_fingerprint"] == "fp-depth-1"
    assert action["escalation"] is True
