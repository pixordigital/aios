"""Slack native Approve/Deny buttons (block_actions) on founder reports.

Gate: signature verified with the connection secret AND clicker must be the
`slack_user_id` configured on that connection. Decision executes through the
same approve_action/reject_action path as the dashboard.
"""
import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from aios.db.models import ChannelConnection, PendingAction

SECRET = "whsec-test"


def _sign(body: str, ts: str | None = None, secret: str = SECRET) -> dict:
    ts = ts or str(int(time.time()))
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:{body}".encode(),
                           hashlib.sha256).hexdigest()
    return {"content-type": "application/x-www-form-urlencoded",
            "x-slack-request-timestamp": ts, "x-slack-signature": sig}


def _payload(action_id: str, user_id: str = "U_FOUNDER", verb: str = "approve") -> dict:
    return {
        "type": "block_actions",
        "user": {"id": user_id},
        "channel": {"id": "C_OFFICE"},
        "message": {
            "ts": "123.456",
            "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": "report"}},
                {"type": "actions", "elements": [
                    {"type": "button", "value": f"{verb}:{action_id}"}]},
            ],
        },
        "actions": [{"action_id": "hitl_approve", "value": f"{verb}:{action_id}"}],
    }


async def _wait_status(test_session, action, expected: str, tries: int = 50):
    """Decision runs in a BackgroundTask after the ack; poll briefly."""
    for _ in range(tries):
        await test_session.refresh(action)
        if action.status == expected:
            return
        await asyncio.sleep(0.1)
    raise AssertionError(f"status stuck at {action.status!r}, expected {expected!r}")


async def _fake_enqueue_inline(name, **kwargs):
    assert name == "aios.tasks.jobs.slack_decide_job"
    from aios.tasks.jobs import slack_decide_job
    await slack_decide_job(None, **kwargs)


async def _setup(test_session, test_org):
    test_session.add(ChannelConnection(
        org_id=test_org.id, label="founder-office", channel_type="slack",
        config={"bot_token": "xoxb-test", "slack_channel_id": "C_OFFICE",
                "slack_user_id": "U_FOUNDER", "signing_secret": SECRET},
        is_active=True,
    ))
    action = PendingAction(
        org_id=test_org.id, tool_name="send_email", risk="low",
        status="pending", context_summary="HITL: send email needs approval")
    test_session.add(action)
    await test_session.commit()
    await test_session.refresh(action)
    return action


@pytest.mark.asyncio
async def test_slack_approve_button_decides_and_updates_message(
        async_client, test_session, test_org, test_user, monkeypatch):
    action = await _setup(test_session, test_org)
    updates = []
    monkeypatch.setattr("aios.tasks.queue.enqueue_job", _fake_enqueue_inline)
    monkeypatch.setattr(
        "aios.core.meetings.update_slack_message",
        lambda token, channel, ts, blocks, text: updates.append(
            {"channel": channel, "ts": ts, "blocks": blocks, "text": text}) or True,
    )

    payload = _payload(action.id)
    body = urlencode({"payload": json.dumps(payload)})
    resp = await async_client.post("/api/slack/webhook", content=body, headers=_sign(body))
    assert resp.status_code == 200, resp.text

    await _wait_status(test_session, action, "approved")
    assert action.decided_by == test_user.id

    assert len(updates) == 1
    assert updates[0]["channel"] == "C_OFFICE" and updates[0]["ts"] == "123.456"
    labels = [b["text"]["text"] for b in updates[0]["blocks"] if b.get("type") == "section"]
    assert any("Aprovado no Slack" in t for t in labels)
    remaining = [e.get("value") for b in updates[0]["blocks"] if b.get("type") == "actions"
                 for e in b.get("elements", [])]
    assert f"approve:{action.id}" not in remaining


@pytest.mark.asyncio
async def test_slack_reject_button_decides(async_client, test_session, test_org, test_user, monkeypatch):
    action = await _setup(test_session, test_org)
    monkeypatch.setattr("aios.tasks.queue.enqueue_job", _fake_enqueue_inline)
    monkeypatch.setattr(
        "aios.core.meetings.update_slack_message", lambda *a, **k: True)

    payload = _payload(action.id, verb="reject")
    body = urlencode({"payload": json.dumps(payload)})
    resp = await async_client.post("/api/slack/webhook", content=body, headers=_sign(body))
    assert resp.status_code == 200, resp.text

    await _wait_status(test_session, action, "rejected")


@pytest.mark.asyncio
async def test_slack_button_falls_back_when_queue_down(
        async_client, test_session, test_org, test_user, monkeypatch):
    """Redis unreachable -> in-process background task still decides."""
    action = await _setup(test_session, test_org)

    async def _boom(name, **kwargs):
        raise RuntimeError("redis down")

    monkeypatch.setattr("aios.tasks.queue.enqueue_job", _boom)
    monkeypatch.setattr(
        "aios.core.meetings.update_slack_message", lambda *a, **k: True)

    payload = _payload(action.id, verb="reject")
    body = urlencode({"payload": json.dumps(payload)})
    resp = await async_client.post("/api/slack/webhook", content=body, headers=_sign(body))
    assert resp.status_code == 200, resp.text
    await _wait_status(test_session, action, "rejected")


@pytest.mark.asyncio
async def test_approval_manager_writes_naive_decided_at(test_session, test_org):
    """Regression (live e2e 2026-12-10): tz-aware decided_at into the naive
    TIMESTAMP column makes asyncpg reject the CAS update on Postgres —
    every approval (dashboard included) silently failed with 404."""
    from aios.core.approval import approval_manager
    from aios.db.engine import async_session

    row = PendingAction(org_id=test_org.id, tool_name="e2e_probe_tool", status="pending")
    test_session.add(row)
    await test_session.commit()
    await test_session.refresh(row)

    assert await approval_manager.approve(row.id, decided_by="tester", org_id=test_org.id) is True
    async with async_session() as sess:
        fresh = await sess.get(PendingAction, row.id)
        assert fresh.status == "approved"
        assert fresh.decided_at is not None and fresh.decided_at.tzinfo is None


@pytest.mark.asyncio
async def test_slack_button_refuses_non_founder_clicker(
        async_client, test_session, test_org):
    action = await _setup(test_session, test_org)
    payload = _payload(action.id, user_id="U_INTRUDER")
    body = urlencode({"payload": json.dumps(payload)})
    resp = await async_client.post("/api/slack/webhook", content=body, headers=_sign(body))
    assert resp.status_code == 403

    await test_session.refresh(action)
    assert action.status == "pending"


@pytest.mark.asyncio
async def test_slack_button_refuses_bad_signature(async_client, test_session, test_org):
    action = await _setup(test_session, test_org)
    payload = _payload(action.id)
    body = urlencode({"payload": json.dumps(payload)})
    resp = await async_client.post(
        "/api/slack/webhook", content=body, headers=_sign(body, secret="wrong-secret"))
    assert resp.status_code == 401

    await test_session.refresh(action)
    assert action.status == "pending"
