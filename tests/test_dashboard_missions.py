"""Dashboard loop view: owner sees mission spend, tasks, verification, can cancel."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from aios.config import settings
from aios.governance.mission import (
    MissionSpec,
    MissionTaskSpec,
    awalk_mission_to,
    create_mission,
    load_mission_tasks,
)


def _cookie_for(user):
    return jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


def _spec() -> MissionSpec:
    return MissionSpec(
        org_slug="test-org",
        title="Draft pricing",
        objective="Draft the pricing page",
        success_criteria=["two tiers"],
        budget=1.0,
        tasks=[
            MissionTaskSpec(
                key="draft",
                name="Draft",
                agent="worker",
                expected_deliverable="pricing draft",
            )
        ],
    )


async def _executing_mission(session, org, user):
    mission = await create_mission(session, _spec(), user.id, org_id=org.id)
    await awalk_mission_to(mission, "awaiting_approval", db=session)
    await awalk_mission_to(mission, "approved", db=session)
    await awalk_mission_to(mission, "executing", db=session)
    task = (await load_mission_tasks(session, mission.id))[0]
    task.status = "completed"
    task.attempt = 1
    task.outcome_evidence = {
        "verification": {"ok": True, "source": "judge", "reason": "two tiers present"}
    }
    mission.extra_data = {"spent": 0.25}
    await session.commit()
    return mission


@pytest.mark.asyncio(loop_scope="function")
async def test_mission_list_shows_state_budget_and_task(
    async_client, test_session, test_org, test_user
):
    mission = await _executing_mission(test_session, test_org, test_user)
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    page = await async_client.get("/dashboard/missions")
    assert page.status_code == 200
    assert "Draft pricing" in page.text
    assert "executing" in page.text
    assert "0.25 / 1.00" in page.text

    detail = await async_client.get(f"/dashboard/missions/{mission.id}")
    assert detail.status_code == 200
    assert "Draft pricing" in detail.text
    assert "two tiers" in detail.text
    assert "two tiers present" in detail.text
    assert "passou" in detail.text


@pytest.mark.asyncio(loop_scope="function")
async def test_mission_detail_is_org_scoped(
    async_client, test_session, test_org, second_org, test_user
):
    other = await create_mission(
        test_session, _spec(), test_user.id, org_id=second_org.id
    )
    await test_session.commit()
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    page = await async_client.get("/dashboard/missions")
    assert other.id not in page.text

    detail = await async_client.get(f"/dashboard/missions/{other.id}")
    assert detail.status_code == 404


@pytest.mark.asyncio(loop_scope="function")
async def test_cancel_mission_from_dashboard(
    async_client, test_session, test_org, test_user
):
    mission = await _executing_mission(test_session, test_org, test_user)
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    res = await async_client.post(
        f"/dashboard/missions/{mission.id}/cancel",
        follow_redirects=False,
        headers={"referer": f"http://test/dashboard/missions/{mission.id}"},
    )
    assert res.status_code == 303

    await test_session.refresh(mission)
    assert mission.state == "cancelled"
