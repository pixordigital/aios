"""Mission domain, persistence and API contract."""

import pytest

from aios.governance.mission import (
    Mission,
    MissionEvent,
    MissionSpec,
    MissionTask,
    MissionTaskSpec,
    MissionTransitionError,
    can_transition_mission,
    awalk_mission_to,
    create_mission,
    load_mission_tasks,
    transition_mission,
)
from aios.governance.ocp import Department
from sqlalchemy import select


def _spec(**overrides) -> MissionSpec:
    base = {
        "org_slug": "test-org",
        "title": "Launch follow-up",
        "objective": "Follow up every qualified lead",
        "desired_outcome": "Every lead gets a reply within one day",
        "success_criteria": ["all leads contacted"],
        "priority": 2,
        "origin": "human",
        "risk_class": "medium",
        "tasks": [
            MissionTaskSpec(key="prepare", name="Prepare list", kind="agent"),
            MissionTaskSpec(
                key="send", name="Send follow-up", kind="agent", depends_on=["prepare"]
            ),
        ],
    }
    base.update(overrides)
    return MissionSpec(**base)


def test_lifecycle_graph_matches_roadmap():
    assert can_transition_mission("draft", "submitted")
    assert can_transition_mission("submitted", "evaluating")
    assert can_transition_mission("evaluating", "planned")
    assert can_transition_mission("planned", "awaiting_approval")
    assert can_transition_mission("awaiting_approval", "approved")
    assert can_transition_mission("approved", "executing")
    assert can_transition_mission("executing", "waiting")
    assert can_transition_mission("blocked", "replanning")
    assert can_transition_mission("replanning", "planned")
    assert can_transition_mission("executing", "completed")
    assert can_transition_mission("executing", "cancelled")
    assert not can_transition_mission("completed", "executing")
    assert not can_transition_mission("draft", "executing")
    assert not can_transition_mission("planned", "completed")


@pytest.mark.asyncio
async def test_transition_helper_rejects_illegal_and_records_events(test_session, test_org):
    mission = Mission(org_id=test_org.id, objective="x", state="draft")
    test_session.add(mission)
    await test_session.commit()

    with pytest.raises(MissionTransitionError):
        transition_mission(mission, "executing", db=test_session)
    assert mission.state == "draft"

    transition_mission(mission, "submitted", actor_id="u1", db=test_session, reason="go")
    await test_session.commit()
    assert mission.state == "submitted"
    events = (
        await test_session.execute(
            select(MissionEvent).where(MissionEvent.mission_id == mission.id)
        )
    ).scalars().all()
    assert [(e.from_state, e.to_state) for e in events] == [("draft", "submitted")]


@pytest.mark.asyncio
async def test_direct_state_write_fails_on_flush(test_session, test_org):
    mission = Mission(org_id=test_org.id, objective="x", state="draft")
    test_session.add(mission)
    await test_session.commit()

    mission.state = "completed"
    with pytest.raises(MissionTransitionError):
        await test_session.flush()
    await test_session.rollback()


@pytest.mark.asyncio
async def test_create_mission_persists_graph_and_defers_dependencies(test_session, test_org, test_user):
    mission = await create_mission(test_session, _spec(), test_user.id, org_id=test_org.id)
    await test_session.commit()

    assert mission.state == "planned"
    rows = (
        await test_session.execute(
            select(MissionTask)
            .where(MissionTask.mission_id == mission.id)
            .order_by(MissionTask.created_at)
        )
    ).scalars().all()
    assert [r.task_key for r in rows] == ["prepare", "send"]
    assert rows[0].depends_on == []
    assert rows[1].depends_on == ["prepare"]
    assert mission.plan_hash and len(mission.plan_hash) == 64
    events = (
        await test_session.execute(
            select(MissionEvent).where(MissionEvent.mission_id == mission.id)
        )
    ).scalars().all()
    assert [e.to_state for e in events] == ["draft", "submitted", "evaluating", "planned"]


def test_dependency_cycle_and_unknown_dependency_are_rejected():
    with pytest.raises(ValueError):
        MissionSpec(
            org_slug="test-org",
            objective="x",
            tasks=[
                MissionTaskSpec(key="a", name="a", depends_on=["b"]),
                MissionTaskSpec(key="b", name="b", depends_on=["a"]),
            ],
        )
    with pytest.raises(ValueError):
        MissionSpec(
            org_slug="test-org",
            objective="x",
            tasks=[MissionTaskSpec(key="a", name="a", depends_on=["missing"])],
        )


@pytest.mark.asyncio
async def test_mission_api_create_get_list_cancel_and_replan(auth_client, test_org):
    dept = Department(org_id=test_org.id, name="Sales", slug="sales")
    # Department fixture write goes through the same test session as the API.
    from aios.db.engine import async_session

    async with async_session() as session:
        session.add(dept)
        await session.commit()
        await session.refresh(dept)

    body = _spec(department="sales").model_dump(mode="json")
    created = await auth_client.post("/api/missions", json=body)
    assert created.status_code == 200, created.text
    payload = created.json()
    mission_id = payload["id"]
    assert payload["state"] == "planned"
    assert [t["task_key"] for t in payload["tasks"]] == ["prepare", "send"]

    fetched = await auth_client.get(f"/api/missions/{mission_id}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["objective"] == payload["objective"]

    listed = await auth_client.get("/api/missions")
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == mission_id for item in listed.json()["items"])

    replanned = await auth_client.post(
        f"/api/missions/{mission_id}/replan",
        json={"tasks": [{"key": "one", "name": "One", "kind": "agent"}]},
    )
    assert replanned.status_code == 200, replanned.text
    assert replanned.json()["state"] == "planned"
    assert [t["task_key"] for t in replanned.json()["tasks"] if t["status"] != "superseded"] == ["one"]

    cancelled = await auth_client.post(f"/api/missions/{mission_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["state"] == "cancelled"

    again = await auth_client.post(f"/api/missions/{mission_id}/cancel")
    assert again.status_code == 400

    missing = await auth_client.get("/api/missions/does-not-exist")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_mission_task_stage_contract_persists(test_session, test_org, test_user):
    spec = _spec(
        tasks=[
            MissionTaskSpec(
                key="research",
                name="Research",
                agent="worker",
                stage_contract="company_research",
                stage_fingerprint="a" * 64,
            )
        ]
    )
    mission = await create_mission(test_session, spec, test_user.id, org_id=test_org.id)
    await test_session.commit()

    tasks = {t.task_key: t for t in await load_mission_tasks(test_session, mission.id)}
    assert tasks["research"].stage_contract == "company_research"
    assert tasks["research"].stage_fingerprint == "a" * 64


def test_mission_task_stage_contract_requires_valid_shape():
    with pytest.raises(ValueError):
        MissionTaskSpec(key="bad", name="Bad", stage_contract="Bad_Stage")
    with pytest.raises(ValueError):
        MissionTaskSpec(key="bad", name="Bad", stage_fingerprint="not-a-fingerprint")


@pytest.mark.asyncio
async def test_mission_status_endpoint_returns_read_only_rollup(
    auth_client, test_session, test_org, test_user
):
    mission = await create_mission(test_session, _spec(), test_user.id, org_id=test_org.id)
    await test_session.commit()

    fetched = await auth_client.get(f"/api/missions/{mission.id}/status")
    assert fetched.status_code == 200, fetched.text
    payload = fetched.json()
    assert payload["state"] == "planned"
    assert payload["task_counts"] == {"pending": 2}
    assert payload["blocked_task_keys"] == []
    assert isinstance(payload["recent_events"], list)
    assert payload["outcome_evidence"] == []

    missing = await auth_client.get("/api/missions/does-not-exist/status")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_mission_control_overview_is_org_scoped(auth_client, test_session, test_org, test_user):
    mission = await create_mission(test_session, _spec(), test_user.id, org_id=test_org.id)
    await test_session.commit()

    overview = await auth_client.get("/api/mission-control/overview")
    assert overview.status_code == 200, overview.text
    assert overview.json()["org_id"] == test_org.id
    assert overview.json()["running_count"] == 0
    assert overview.json()["blocked_count"] == 0

    await awalk_mission_to(mission, "executing", db=test_session)
    await test_session.commit()

    overview = await auth_client.get("/api/mission-control/overview")
    assert overview.status_code == 200, overview.text
    assert overview.json()["running_count"] == 1
    assert overview.json()["blocked_count"] == 0
