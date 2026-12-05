"""Event -> task materialization + default event subscription bindings."""

from types import SimpleNamespace

import pytest

from aios.core.event_task_materialization import task_specs_for_event, materialize_event_tasks
from aios.core.events import EventEnvelope, agent_matches_event, default_event_agent_names


def _ev(event_type: str, payload: dict | None = None, idempotency_key: str = "", org_id: str = "org-1") -> EventEnvelope:
    return EventEnvelope(
        event_type=event_type,
        org_id=org_id,
        payload=payload or {},
        idempotency_key=idempotency_key,
    )


def test_task_specs_for_event_message_received():
    ev = _ev("message.received", {"text": "hi"}, idempotency_key="msg:1")
    specs = task_specs_for_event(ev)
    assert len(specs) == 1
    spec = specs[0]
    assert spec.key == "msg:1"
    assert spec.kind == "agent"
    assert spec.name == "message.received"
    assert "hi" in spec.instruction
    assert spec.payload["event_id"] == ev.event_id


def test_task_specs_for_event_stage_wildcard():
    ev = _ev("crm.stage_changed.won", {"deal_id": "d1"}, idempotency_key="crm-stage:d1:open->won")
    specs = task_specs_for_event(ev)
    assert len(specs) == 1
    assert specs[0].name == "crm.stage_changed.won"


def test_task_specs_for_event_unknown_event_type():
    ev = _ev("security.authz.denied", {})
    assert task_specs_for_event(ev) == []


def test_default_event_agent_names_covers_agent_events_bindings():
    names = default_event_agent_names("crm.stage_changed.won")
    assert "sales-closer" in names
    assert "sales-manager" in names
    assert default_event_agent_names("security.authz.denied") == set()


def test_agent_matches_event_default_binding():
    agent = SimpleNamespace(name="sales-closer", extra_data=None)
    assert agent_matches_event(agent, "crm.stage_changed.won")
    assert not agent_matches_event(SimpleNamespace(name="nobody", extra_data=None), "crm.stage_changed.won")


@pytest.mark.asyncio
async def test_materialize_event_tasks_creates_mission_once(test_session, test_org, monkeypatch):
    import aios.core.event_task_materialization as mod

    async def fake_claim(ev, ttl=86400):
        return True

    monkeypatch.setattr(mod, "claim_idempotency", fake_claim)
    ev = _ev("message.received", {"text": "hi"}, idempotency_key="msg:1", org_id=test_org.id)
    specs = await materialize_event_tasks(ev, db=test_session)
    assert len(specs) == 1
    from sqlalchemy import select

    from aios.governance.mission import Mission

    rows = (
        await test_session.execute(select(Mission))
    ).scalars().all()
    assert len(rows) == 1
    from aios.governance.mission import MissionTask

    tasks = (
        await test_session.execute(select(MissionTask))
    ).scalars().all()
    assert len(tasks) == 1
    assert tasks[0].task_key == "msg:1"


@pytest.mark.asyncio
async def test_materialize_event_tasks_skips_redelivered_event(test_session, test_org, monkeypatch):
    import aios.core.event_task_materialization as mod

    calls = []

    async def fake_claim(ev, ttl=86400):
        calls.append(ev.idempotency_key)
        return len(calls) == 1

    monkeypatch.setattr(mod, "claim_idempotency", fake_claim)
    ev = _ev("message.received", {"text": "hi"}, idempotency_key="msg:1", org_id=test_org.id)
    first = await materialize_event_tasks(ev, db=test_session)
    second = await materialize_event_tasks(ev)
    assert len(first) == 1
    assert second == []
    from sqlalchemy import select

    from aios.governance.mission import Mission

    rows = (
        await test_session.execute(select(Mission))
    ).scalars().all()
    assert len(rows) == 1
