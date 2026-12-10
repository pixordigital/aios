"""Recurring scheduled business runs: due checks + pending-approval creation."""

from datetime import datetime, timedelta, timezone

import aios.core.business_run as business_run
import aios.core.cron_scheduler as cs


def test_recurring_due_disabled_and_missing_cron():
    now = datetime(2026, 1, 1, 12, 0, 0)
    base = {
        "cron": "* * * * *",
        "last_created_at": (now - timedelta(minutes=5)).isoformat(),
    }
    assert cs._recurring_due({**base, "enabled": False}, now) is False
    assert cs._recurring_due({**base, "cron": ""}, now) is False
    assert cs._recurring_due({**base, "cron": "   "}, now) is False


def test_recurring_due_past_future_and_invalid_cron():
    now = datetime(2026, 1, 1, 12, 0, 0)
    base = {"cron": "* * * * *", "last_created_at": ""}
    past = {**base, "last_created_at": (now - timedelta(minutes=5)).isoformat()}
    future = {**base, "last_created_at": (now + timedelta(minutes=5)).isoformat()}
    assert cs._recurring_due(past, now) is True
    assert cs._recurring_due(future, now) is False
    assert cs._recurring_due({**past, "cron": "not-a-cron"}, now) is False


async def test_recurring_business_runs_tick_creates_pending_approval(test_db_session, test_org, monkeypatch):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    old_last = (now - timedelta(minutes=5)).isoformat()
    item = {
        "name": "Weekly renewal",
        "cron": "* * * * *",
        "spec": {
            "steps": [
                {"kind": "business", "name": "Send invoice", "adapter": "x", "action": "y"}
            ]
        },
        "last_created_at": old_last,
    }
    test_org.extra_data = {
        **(test_org.extra_data or {}),
        "founder_user_id": "founder-1",
        "recurring_business_runs": [item],
    }
    await test_db_session.commit()

    calls = []

    async def fake_create_business_run(sess, spec, created_by):
        calls.append((spec, created_by))
        return {"run_task_id": "run", "decision_id": "decision", "plan_hash": "hash"}

    monkeypatch.setattr(business_run, "create_business_run", fake_create_business_run)

    await cs._recurring_business_runs_tick()

    assert len(calls) == 1
    spec, created_by = calls[0]
    assert spec.org_slug == test_org.slug
    assert spec.title == "Weekly renewal"
    assert created_by == "founder-1"

    await test_db_session.refresh(test_org)
    recurring = test_org.extra_data["recurring_business_runs"]
    assert recurring[0]["last_created_at"] != old_last
    datetime.fromisoformat(recurring[0]["last_created_at"])


async def test_recurring_business_runs_tick_arms_empty_last_created_at(test_db_session, test_org, monkeypatch):
    test_org.extra_data = {
        **(test_org.extra_data or {}),
        "recurring_business_runs": [
            {
                "name": "Daily scan",
                "cron": "0 9 * * *",
                "spec": {
                    "steps": [
                        {"kind": "business", "name": "Scan", "adapter": "x", "action": "y"}
                    ]
                },
                "last_created_at": "",
            }
        ],
    }
    await test_db_session.commit()

    called = []

    async def fake_create_business_run(sess, spec, created_by):
        called.append(spec)
        return {"ok": True}

    monkeypatch.setattr(business_run, "create_business_run", fake_create_business_run)

    await cs._recurring_business_runs_tick()

    assert called == []
    await test_db_session.refresh(test_org)
    stamped = test_org.extra_data["recurring_business_runs"][0]["last_created_at"]
    assert stamped
    parsed = datetime.fromisoformat(stamped)
    assert parsed.tzinfo is None
