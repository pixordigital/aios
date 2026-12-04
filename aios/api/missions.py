"""Mission API: create, inspect, list, cancel and replan.

The old `/api/business-runs` routes stay as compatibility routes. Approval and
execution stay on the existing decision + SharedTask paths; this router only
owns the mission record and its plan graph.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from aios.api.deps import get_current_user, get_org_id, verify_org_access_async
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import Organization
from aios.governance.mission import (
    Mission,
    MissionEvent,
    MissionPlan,
    MissionSpec,
    MissionTransitionError,
    cancel_mission,
    create_mission,
    load_mission_tasks,
    mission_status_to_dict,
    mission_to_dict,
    replan_mission,
)

router = APIRouter(prefix="/api/missions", tags=["missions"])


async def _load(db, mission_id: str):
    mission = await db.get(Mission, mission_id)
    return mission


@router.post("")
async def create_mission_endpoint(
    body: MissionSpec,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    org = await db.get(Organization, org_id)
    if org is None or org.slug != body.org_slug:
        raise HTTPException(403, "org_slug does not match authenticated organization")
    try:
        mission = await create_mission(db, body, user.id, org_id=org.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await db.commit()
    tasks = await load_mission_tasks(db, mission.id)
    return mission_to_dict(mission, tasks)


@router.get("")
async def list_missions(
    limit: int = 100,
    offset: int = 0,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    rows = (
        await db.execute(
            select(Mission)
            .where(Mission.org_id == org_id)
            .order_by(Mission.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return {"items": [mission_to_dict(m) for m in rows], "limit": limit, "offset": offset}


@router.get("/{mission_id}")
async def get_mission(
    mission_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    mission = await _load(db, mission_id)
    await verify_org_access_async(
        org_id, mission, db=db, actor_id=user.id, source="api.missions.get"
    )
    tasks = await load_mission_tasks(db, mission.id)
    return mission_to_dict(mission, tasks)


@router.get("/{mission_id}/status")
async def get_mission_status(
    mission_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    mission = await _load(db, mission_id)
    await verify_org_access_async(
        org_id, mission, db=db, actor_id=user.id, source="api.missions.status"
    )
    tasks = await load_mission_tasks(db, mission.id)
    events = (
        await db.execute(
            select(MissionEvent)
            .where(MissionEvent.mission_id == mission.id)
            .order_by(MissionEvent.created_at.desc())
            .limit(20)
        )
    ).scalars().all()
    # Read-only rollup over existing mission state; no execution, no writes.
    return mission_status_to_dict(mission, tasks, events)


@router.post("/{mission_id}/cancel")
async def cancel_mission_endpoint(
    mission_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    mission = await _load(db, mission_id)
    await verify_org_access_async(
        org_id, mission, db=db, actor_id=user.id, source="api.missions.cancel"
    )
    try:
        await cancel_mission(db, mission, actor_id=user.id, reason="cancelled via API")
    except MissionTransitionError as exc:
        raise HTTPException(400, str(exc)) from exc
    await db.commit()
    tasks = await load_mission_tasks(db, mission.id)
    return mission_to_dict(mission, tasks)


mission_control_router = APIRouter(prefix="/api/mission-control", tags=["mission-control"])


@mission_control_router.get("/overview")
async def mission_control_overview(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Org-scoped mission control counts. Read-only."""
    rows = (
        await db.execute(select(Mission).where(Mission.org_id == org_id))
    ).scalars().all()
    running = [m for m in rows if m.state in ("executing", "waiting")]
    blocked = [m for m in rows if m.state == "blocked"]
    return {
        "org_id": org_id,
        "running_count": len(running),
        "blocked_count": len(blocked),
        "running_missions": [mission_to_dict(m) for m in running],
        "blocked_missions": [mission_to_dict(m) for m in blocked],
    }


@router.post("/{mission_id}/replan")
async def replan_mission_endpoint(
    mission_id: str,
    body: MissionPlan,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    mission = await _load(db, mission_id)
    await verify_org_access_async(
        org_id, mission, db=db, actor_id=user.id, source="api.missions.replan"
    )
    try:
        await replan_mission(
            db, mission, body.tasks, actor_id=user.id, reason="replan via API"
        )
    except (ValueError, MissionTransitionError) as exc:
        raise HTTPException(400, str(exc)) from exc
    await db.commit()
    tasks = await load_mission_tasks(db, mission.id)
    return mission_to_dict(mission, tasks)
