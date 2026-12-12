"""Event materialization retired: no builders, no missions from events.

Event execution is dispatch_event -> proactive_event_job. Materialized
missions were lifecycle-dead (planned forever, never dispatched), and prod
history shows zero executions — builders were removed rather than kept
creating dead rows.
"""

from types import SimpleNamespace

import pytest

from aios.core.event_task_materialization import EVENT_TASK_BUILDERS, materialize_event_tasks, task_specs_for_event
from aios.core.events import EventEnvelope, agent_matches_event, default_event_agent_names


def _ev(event_type: str, payload: dict | None = None, idempotency_key: str = "", org_id: str = "org-1") -> EventEnvelope:
    return EventEnvelope(
        event_type=event_type,
        org_id=org_id,
        payload=payload or {},
        idempotency_key=idempotency_key,
    )


def test_no_builders_registered():
    assert EVENT_TASK_BUILDERS == {}


@pytest.mark.parametrize("event_type", [
    "message.received",
    "crm.stage_changed.won",
    "crm.deal_stalled",
    "sales.drop_detected",
    "agent.proactive_completed",
    "agent.workday_completed",
    "automations.webhook",
    "security.authz.denied",
])
def test_task_specs_for_event_always_empty(event_type):
    assert task_specs_for_event(_ev(event_type, {"text": "hi"})) == []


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
async def test_materialize_event_tasks_creates_no_mission(test_session, test_org):
    ev = _ev("message.received", {"text": "hi"}, idempotency_key="msg:1", org_id=test_org.id)
    specs = await materialize_event_tasks(ev, db=test_session)
    assert specs == []
    from sqlalchemy import select

    from aios.governance.mission import Mission

    rows = (await test_session.execute(select(Mission))).scalars().all()
    assert rows == []
