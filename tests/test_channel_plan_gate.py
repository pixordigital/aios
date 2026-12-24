"""Plan channel allowlist: a free org must not create channels its plan does
not list (PLANS[plan].channels), mirroring the evolution instance limit."""

import pytest
from fastapi import HTTPException

from aios.schemas import ChannelCreate
from aios.api.channels import create_channel


class _FakeUser:
    id = "u1"


async def test_free_plan_blocks_evolution_channel(test_db_session):
    from aios.db.models import Organization

    org = Organization(name="Free Org", slug="free-org", extra_data={"plan": "free"})
    test_db_session.add(org)
    await test_db_session.commit()
    await test_db_session.refresh(org)

    body = ChannelCreate(label="x", channel_type="evolution")
    with pytest.raises(HTTPException) as ei:
        await create_channel(body=body, db=test_db_session, org_id=org.id, user=_FakeUser())
    assert ei.value.status_code == 400


async def test_free_plan_allows_web_channel(test_db_session):
    from aios.db.models import Organization

    org = Organization(name="Free Org 2", slug="free-org-2", extra_data={"plan": "free"})
    test_db_session.add(org)
    await test_db_session.commit()
    await test_db_session.refresh(org)

    body = ChannelCreate(label="x", channel_type="web")
    # Gate must pass for web (allowed for free); the call proceeds to the
    # normal create path and must not raise the plan HTTPException.
    await create_channel(body=body, db=test_db_session, org_id=org.id, user=_FakeUser())
