from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from aios.core.audit import log_audit
from aios.db.backend import get_db_backend, DatabaseBackend
from aios.db.models import Agent, Team
from aios.schemas import TeamAssignRequest, TeamCreate, TeamOut, PageResponse
from .deps import get_current_user, get_org_id, verify_org_access_async

router = APIRouter(prefix="/api/teams", tags=["teams"])


async def _get_team_or_404(
    db: DatabaseBackend,
    team_id: str,
    org_id: str,
    *,
    actor_id: str | None = None,
    actor_type: str | None = "human",
    source: str = "teams.api.team_lookup",
) -> Team:
    team = await db.get(Team, team_id)
    try:
        await verify_org_access_async(
            org_id,
            team,
            db=db,
            actor_id=actor_id,
            actor_type=actor_type,
            source=source,
            payload={"team_id": str(team_id)},
        )
    except HTTPException:
        if team is not None and str(getattr(team, "org_id", "")) != str(org_id):
            await db.commit()
        raise
    return team


@router.post("", response_model=TeamOut)
async def create_team(
    body: TeamCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    # quota P0-14: API directa não burla PLANS (bypass em internal_mode)
    from aios.config import PLANS, settings
    from aios.db.models import Organization as _Org
    from sqlalchemy import func as _func
    org = await db.get(_Org, org_id)
    plan = ((org.extra_data or {}).get("plan", "free") if org else "free")
    if not settings.internal_mode and plan not in ("unlimited",):
        limits = PLANS.get(plan, PLANS["free"])
        cnt = (await db.execute(select(_func.count(Team.id)).where(Team.org_id == org_id))).scalar() or 0
        if cnt >= int(limits.get("max_teams") or 1):
            raise HTTPException(403, detail=f"quota max_teams {limits['max_teams']} for {plan}")
    # todo time tem manager: sem lider nao ha como coordenar nem escalar
    if not body.manager_agent_id:
        agent_count = (await db.execute(select(_func.count(Agent.id)).where(Agent.org_id == org_id))).scalar() or 0
        if agent_count > 0:
            raise HTTPException(422, detail="manager_agent_id required: every team needs a manager")
    if body.manager_agent_id:
        _m = await db.get(Agent, body.manager_agent_id)
        if not _m or _m.org_id != org_id:
            raise HTTPException(422, detail="manager_agent_id invalid or belongs to another org")
    team = Team(
        org_id=org_id,
        name=body.name,
        routing_strategy=body.routing_strategy,
        manager_agent_id=body.manager_agent_id or None,
        extra_data=body.extra_data,
    )
    db.add(team)
    await db.commit()
    await db.refresh(team)
    await log_audit(db, org_id, "team.create", "team", user_id=user.id, resource_id=team.id, details={"name": team.name})
    return team


@router.get("", response_model=PageResponse[TeamOut])
async def list_teams(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    raw = (await db.execute(
        select(Team).where(Team.org_id == org_id).order_by(Team.created_at.desc()).limit(limit + 1).offset(offset)
    )).scalars().all()
    has_more = len(raw) > limit
    raw = raw[:limit]
    # Defensive serialization: prod rows may have NULL/empty fields or odd shapes;
    # never 500 on listing. (TeamOut now also tolerates missing optionals.)
    items = [
        {
            "id": str(t.id),
            "name": t.name or "",
            "routing_strategy": t.routing_strategy or "supervisor",
            "extra_data": t.extra_data or {},
            "org_id": t.org_id,
            "agents": [
                {"id": str(getattr(a, "id", "")), "name": getattr(a, "name", "") or ""}
                for a in (getattr(t, "agents", None) or [])
            ],
            "created_at": getattr(t, "created_at", None),
        }
        for t in raw
    ]
    next_cursor = str(offset + limit) if has_more else None
    try:
        total = (await db.execute(
            select(__import__('sqlalchemy').func.count(Team.id)).where(Team.org_id == org_id)
        )).scalar()
    except Exception:
        total = len(items)
    return PageResponse(items=items, next_cursor=next_cursor, has_more=has_more, total=total)


@router.get("/{team_id}", response_model=TeamOut)
async def get_team(
    team_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    return await _get_team_or_404(
        db,
        team_id,
        org_id,
        actor_id=user.id,
        source="teams.api.get_team",
    )


@router.delete("/{team_id}")
async def delete_team(
    team_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    team = await _get_team_or_404(
        db,
        team_id,
        org_id,
        actor_id=user.id,
        source="teams.api.delete_team",
    )
    await log_audit(db, org_id, "team.delete", "team", user_id=user.id, resource_id=team_id, details={"name": team.name})
    await db.delete(team)
    await db.commit()
    return {"ok": True}


@router.post("/{team_id}/agents")
async def assign_agents(
    team_id: str,
    body: TeamAssignRequest,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    team = await _get_team_or_404(
        db,
        team_id,
        org_id,
        actor_id=user.id,
        source="teams.api.assign_agents",
    )

    result = await db.execute(
        select(Agent).where(
            Agent.id.in_(body.agent_ids),
            Agent.org_id == org_id,
        )
    )
    agents = result.scalars().all()
    team.agents = agents
    await db.commit()
    await db.refresh(team)
    return {
        "id": team.id,
        "name": team.name,
        "routing_strategy": team.routing_strategy,
        "extra_data": team.extra_data,
        "org_id": team.org_id,
        "agents": [{"id": a.id, "name": a.name, "agent_type": a.agent_type} for a in team.agents],
        "created_at": str(team.created_at) if team.created_at else None,
    }


@router.get("/{team_id}/package")
async def export_team_package_route(
    team_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Export a portable team package (secret-scrubbed)."""
    from aios.core.team_package import export_team_package

    await _get_team_or_404(
        db, team_id, org_id,
        actor_id=user.id,
        source="teams.api.export_package",
    )
    try:
        return await export_team_package(db, org_id, team_id)
    except ValueError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


@router.post("/package/preview")
async def preview_team_package_route(
    body: dict,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    from aios.core.team_package import preview_team_package

    try:
        return await preview_team_package(db, org_id, body.get("package") or body)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post("/package/import")
async def import_team_package_route(
    body: dict,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Import a team package. Agents/skills land paused unless activate=true."""
    from aios.core.team_package import import_team_package

    try:
        result = await import_team_package(
            db, org_id, body.get("package") or body,
            collision=str(body.get("collision") or "rename"),
            activate=bool(body.get("activate", False)),
        )
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    await db.commit()
    await log_audit(
        db, org_id, "team.package_import", "team", user_id=user.id,
        resource_id=result["team_id"],
        details={"created_agents": len(result["created_agents"]), "activated": result["activated"]},
    )
    return result
