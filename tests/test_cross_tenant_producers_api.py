"""Cross-tenant telemetry coverage for meta producers."""

import pytest
from sqlalchemy import select

from aios.db.models import Agent
from aios.governance.security import SecurityEvent

EVENT_TYPE = "security.cross_tenant.blocked"


async def _events(db):
    rows = (
        await db.execute(select(SecurityEvent).where(SecurityEvent.event_type == EVENT_TYPE))
    ).scalars().all()
    return list(rows)


def _assert_event(event, *, org_id, actor_id, source, resource_type, resource_org_id, payload):
    assert event.event_type == EVENT_TYPE
    assert event.org_id == org_id
    assert event.actor_type == "human"
    assert event.actor_id == actor_id
    assert event.source == source
    assert event.payload == {
        **payload,
        "metric": "cross_tenant_block",
        "requested_org_id": org_id,
        "resource_org_id": resource_org_id,
        "resource_type": resource_type,
    }


@pytest.mark.asyncio(loop_scope="function")
async def test_meta_apply_keeps_404_and_emits_only_for_foreign_agent(
    auth_client, test_db_session, test_user, second_org
):
    foreign = Agent(org_id=second_org.id, name="Foreign", system_prompt="secret prompt")
    test_db_session.add(foreign)
    await test_db_session.commit()
    await test_db_session.refresh(foreign)

    suggestion = "never echo this suggestion"
    resp = await auth_client.post(
        "/api/meta/apply", json={"agent_id": foreign.id, "suggestion": suggestion}
    )
    assert resp.status_code == 404, resp.text

    rows = await _events(test_db_session)
    assert len(rows) == 1
    _assert_event(
        rows[0],
        org_id=test_user.org_id,
        actor_id=test_user.id,
        source="api.meta.apply_improvement",
        resource_type="Agent",
        resource_org_id=second_org.id,
        payload={"agent_id": foreign.id},
    )
    assert suggestion not in str(rows[0].payload)

    own = Agent(org_id=test_user.org_id, name="Own", system_prompt="own")
    test_db_session.add(own)
    await test_db_session.commit()
    await test_db_session.refresh(own)
    assert (await auth_client.post(
        "/api/meta/apply", json={"agent_id": own.id, "suggestion": "benign"}
    )).status_code == 200
    assert (await auth_client.post(
        "/api/meta/apply", json={"agent_id": "missing-agent", "suggestion": "benign"}
    )).status_code == 404
    assert len(await _events(test_db_session)) == 1
