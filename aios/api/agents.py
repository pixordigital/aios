import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Body, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from aios.core.audit import log_audit
from aios.db.backend import get_db_backend, DatabaseBackend
from aios.db.models import Agent, AgentInstance
from aios.schemas import AgentCreate, AgentOut, AgentUpdate, PageResponse
from pydantic import BaseModel
from aios.templates import apply_template
from aios.core.skill_loader import skill_loader
from .deps import get_current_user, get_org_id, verify_org_access_async

router = APIRouter(prefix="/api/agents", tags=["agents"])
logger = logging.getLogger(__name__)

_AUTONOMY_CONTRACT_FIELDS = ("scope", "hard_rules", "allowed_data", "irreversible_actions", "transfer_phrase")


def _autonomy_enabled(gov: dict | None) -> bool:
    gov = gov or {}
    return gov.get("autonomy") == "autonomous" or gov.get("autonomous") is True


def _validate_autonomy_gate(gov: dict | None, *, previous: dict | None = None) -> None:
    """Only a new autonomous grant needs a written contract + supervision evidence."""
    gov = dict(gov or {})
    if not _autonomy_enabled(gov):
        return
    if previous is not None and _autonomy_enabled(previous):
        return
    contract = gov.get("permission_contract")
    if not isinstance(contract, dict) or any(
        not str(contract.get(k, "")).strip() for k in _AUTONOMY_CONTRACT_FIELDS
    ):
        raise HTTPException(422, "autonomy requires permission_contract: " + ", ".join(_AUTONOMY_CONTRACT_FIELDS))
    supervision = gov.get("supervision")
    try:
        runs = int((supervision or {}).get("runs_completed", 0) or 0)
    except (TypeError, ValueError):
        runs = 0
    if (
        not isinstance(supervision, dict)
        or not str(supervision.get("approved_by", "")).strip()
        or runs < 1
    ):
        raise HTTPException(422, "autonomy requires supervision: runs_completed >= 1 and approved_by")


async def _validate_reports_to(db, org_id: str, reports_to: str | None, agent_id: str | None = None) -> None:
    """Escalation parent must exist in-org, be someone else, and not cycle."""
    if not reports_to:
        return
    if agent_id and reports_to == agent_id:
        raise HTTPException(422, detail="reports_to cannot be the agent itself")
    mgr = await db.get(Agent, reports_to)
    if not mgr or str(mgr.org_id) != str(org_id):
        raise HTTPException(422, detail="reports_to invalid or belongs to another org")
    seen = {str(agent_id)} if agent_id else set()
    cur = mgr
    for _ in range(50):
        parent_id = getattr(cur, "reports_to", None)
        if not parent_id:
            return
        if str(parent_id) in seen:
            raise HTTPException(422, detail="reports_to would create a cycle")
        seen.add(str(parent_id))
        cur = await db.get(Agent, parent_id)
        if not cur or str(cur.org_id) != str(org_id):
            return


async def _get_agent_or_404(
    db: DatabaseBackend,
    agent_id: str,
    org_id: str,
    *,
    actor_id: str | None = None,
    actor_type: str | None = "human",
    source: str = "agents.api.agent_lookup",
) -> Agent:
    agent = await db.get(Agent, agent_id)
    try:
        await verify_org_access_async(
            org_id,
            agent,
            db=db,
            actor_id=actor_id,
            actor_type=actor_type,
            source=source,
            payload={"agent_id": str(agent_id)},
        )
    except HTTPException:
        if agent is not None and str(getattr(agent, "org_id", "")) != str(org_id):
            await db.commit()
        raise
    return agent


@router.post("", response_model=AgentOut)
async def create_agent(
    body: AgentCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    # quota P0-14: API direta não burla dashboard (bypass em internal_mode)
    from aios.config import PLANS, settings
    from aios.db.models import Organization as _Org
    from sqlalchemy import func as _func
    org = await db.get(_Org, org_id)
    plan = ((org.extra_data or {}).get("plan", "free") if org else "free")
    if not settings.internal_mode and plan not in ("unlimited",):
        limits = PLANS.get(plan, PLANS["free"])
        max_agents: int = limits.get("max_agents", 2)
        total_cnt = (await db.execute(select(_func.count(Agent.id)).where(Agent.org_id == org_id))).scalar() or 0
        if total_cnt >= max_agents:
            raise HTTPException(403, detail=f"quota max_agents {max_agents} for {plan}")
    if "governance_config" in body.model_fields_set:
        _validate_autonomy_gate(body.governance_config)
    if body.reports_to:
        await _validate_reports_to(db, org_id, body.reports_to)
    _dup = (await db.execute(
        select(Agent.id).where(Agent.org_id == org_id, Agent.name == body.name)
    )).scalars().first()
    if _dup:
        raise HTTPException(409, detail="agent name already exists in this organization")
    # per-field template fallback (ponytail: minimal, no nested get truthy bug)
    from aios.schemas import _AGENT_LLM_CONFIG_DEFAULT, _AGENT_MEMORY_DEFAULT
    tpl = apply_template(body.agent_type) if body.agent_type != "custom" else None
    final_prompt = body.system_prompt.strip() if body.system_prompt and body.system_prompt.strip() else (tpl.get("system_prompt", "") if tpl else body.system_prompt)
    is_default_llm = body.llm_config == _AGENT_LLM_CONFIG_DEFAULT
    final_llm = body.llm_config if not tpl or not is_default_llm else tpl.get("llm_config", body.llm_config)
    final_tools = body.tools if body.tools else (tpl.get("tools", []) if tpl else [])
    is_default_mem = body.memory_config == _AGENT_MEMORY_DEFAULT
    final_mem = body.memory_config if not tpl or not is_default_mem else tpl.get("memory_config", body.memory_config)
    agent = Agent(
        org_id=org_id,
        name=body.name,
        agent_type=body.agent_type,
        system_prompt=final_prompt,
        llm_config=final_llm,
        tools=final_tools,
        memory_config=final_mem,
        # Was dropped here. Every reader defaults `gov.get("autonomous", True)`
        # to True, so a client that POSTed {"autonomous": false} silently got
        # a fully autonomous HITL agent — the opposite of what it asked for.
        governance_config=body.governance_config or {},
        extra_data=body.extra_data or {},
        reports_to=body.reports_to or None,
    )
    db.add(agent)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, detail="agent name already exists in this organization")
    await db.refresh(agent)

    await log_audit(db, org_id, "agent.create", "agent", user_id=user.id, resource_id=agent.id)

    return agent


@router.post("/external/callback")
async def external_agent_callback(body: dict, request: Request):
    """Result delivery for async external_http agents (per-run token)."""
    from aios.core.external_agent import verify_and_store_callback

    task_id = str(body.get("task_id") or "")
    if not task_id:
        raise HTTPException(422, detail="task_id required")
    token = request.headers.get("x-aios-callback-token") or str(body.get("token") or "")
    ok = await verify_and_store_callback(
        task_id, token, body.get("output"), body.get("error")
    )
    if not ok:
        raise HTTPException(403, detail="invalid or expired callback token")
    return {"ok": True}


@router.get("", response_model=PageResponse[AgentOut])
async def list_agents(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    include_archived: bool = Query(False),
):
    from sqlalchemy import or_
    cond = [Agent.org_id == org_id]
    if not include_archived:
        # Soft-archived agents are hidden by default (reduce listed count); reversible.
        cond.append(or_(Agent.status != "archived", Agent.status.is_(None)))
    items = (await db.execute(
        select(Agent).where(*cond).order_by(Agent.created_at.desc()).limit(limit + 1).offset(offset)
    )).scalars().all()
    has_more = len(items) > limit
    if has_more:
        items = items[:limit]
    next_cursor = str(offset + limit) if has_more else None
    total = (await db.execute(
        select(__import__('sqlalchemy').func.count(Agent.id)).where(*cond)
    )).scalar()
    return PageResponse(items=items, next_cursor=next_cursor, has_more=has_more, total=total)


@router.post("/verify-fleet")
async def verify_fleet(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Kick off background verification of every active agent in the org."""
    from aios.core.fleet_verify import FleetVerifyError, start_fleet_verification

    try:
        state = await start_fleet_verification(db, org_id, user_id=user.id)
    except FleetVerifyError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    return {"ok": True, "state": state}


@router.get("/verify-fleet")
async def verify_fleet_status(
    org_id: str = Depends(get_org_id),
):
    """Poll the current fleet verification run for this org."""
    from aios.core.fleet_verify import get_fleet_state

    return {"ok": True, "state": await get_fleet_state(org_id)}


@router.post("/verify-fleet/cancel")
async def verify_fleet_cancel(
    org_id: str = Depends(get_org_id),
):
    from aios.core.fleet_verify import cancel_fleet_verification

    return {"ok": True, "state": await cancel_fleet_verification(org_id)}


@router.get("/{agent_id}", response_model=AgentOut)
async def get_agent(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.get_agent',
    )
    if (agent.status or "") == "archived":
        # Soft-archived agents are hidden from reads, same as not found.
        raise HTTPException(404, "Agent not found")
    return agent


@router.put("/{agent_id}", response_model=AgentOut)
async def update_agent(
    agent_id: str,
    body: AgentUpdate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.update_agent',
    )

    update_data = body.model_dump(exclude_unset=True)
    if update_data.get("name") and update_data["name"] != agent.name:
        _dup = (await db.execute(
            select(Agent.id).where(
                Agent.org_id == org_id, Agent.name == update_data["name"],
                Agent.id != agent.id,
            )
        )).scalars().first()
        if _dup:
            raise HTTPException(409, detail="agent name already exists in this organization")
    if "governance_config" in update_data and isinstance(update_data["governance_config"], dict):
        _validate_autonomy_gate(update_data["governance_config"], previous=agent.governance_config)
    if "reports_to" in update_data:
        await _validate_reports_to(db, org_id, update_data.get("reports_to"), agent_id=agent.id)
    if "llm_config" in update_data and isinstance(update_data["llm_config"], dict):
        merged = dict(agent.llm_config or {})
        merged.update(update_data["llm_config"])
        agent.llm_config = merged
        update_data.pop("llm_config")
    if "extra_data" in update_data and isinstance(update_data["extra_data"], dict):
        # Merge, don't replace. extra_data holds independent settings
        # (project_path, phone, event_subscriptions); a plain setattr made a
        # client that PUT only one key silently delete the rest.
        merged_extra = dict(agent.extra_data or {})
        merged_extra.update(update_data["extra_data"])
        agent.extra_data = merged_extra
        update_data.pop("extra_data")
    # Invariant: active requires a model (archived/draft may be modelless;
    # owner assigns on unarchive). Deploy probes this; PUT status is the
    # unprobed activation path, so guard the resulting state pre-commit.
    _resulting_status = update_data.get("status", agent.status)
    if (_resulting_status or "") == "active" and not str((agent.llm_config or {}).get("model") or "").strip():
        raise HTTPException(422, detail="active agent requires llm_config.model (assign a model before activating)")
    for key, val in update_data.items():
        setattr(agent, key, val)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, detail="agent name already exists in this organization")
    await db.refresh(agent)

    return agent


@router.delete("/{agent_id}")
async def delete_agent(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.delete_agent',
    )
    await log_audit(db, org_id, "agent.delete", "agent", user_id=user.id, resource_id=agent_id, details={"name": agent.name})
    # Soft-archive instead of hard delete: hard delete breaks FK references
    # (teams/routines/skills/conversations/events...), it 500s. Archived agents
    # are hidden from list_agents; nothing is destroyed; reversible via PUT status.
    # Archived = no model assigned (owner assigns on unarchive, before deploy).
    agent.status = "archived"
    _llm = dict(agent.llm_config or {})
    _llm.pop("model", None)
    agent.llm_config = _llm
    await db.commit()
    return {"ok": True, "status": "archived"}


@router.post("/{agent_id}/deploy", response_model=AgentOut)
async def deploy_agent(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.deploy_agent',
    )
    from aios.core.deployment import DeploymentError, deploy_and_verify

    try:
        await deploy_and_verify(db, agent, org_id, user_id=user.id)
    except DeploymentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
    return agent


@router.post("/{agent_id}/verify")
async def verify_agent_endpoint(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Re-probe a live agent without changing its deployment state."""
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.verify_agent',
    )
    from aios.core.deployment import DeploymentError, verify_agent

    try:
        result = await verify_agent(db, agent, org_id, user_id=user.id)
    except DeploymentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
    return {"ok": True, "status": agent.status, "evidence": result["evidence"]}


@router.post("/{agent_id}/canary/promote")
async def promote_canary(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.promote_canary',
    )
    rows = (
        await db.execute(
            select(AgentInstance).where(AgentInstance.agent_id == agent_id, AgentInstance.status == "running")
        )
    ).scalars().all()
    canary = next((r for r in rows if (r.extra_data or {}).get("canary")), None)
    if not canary:
        raise HTTPException(400, detail="no canary deployment found")
    canary.extra_data = {**(canary.extra_data or {}), "canary": False, "promoted_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()}
    for r in rows:
        if r.id != canary.id:
            r.status = "stopped"
    await log_audit(db, org_id, "agent.canary.promote", "agent", user_id=user.id, resource_id=agent_id)
    await db.commit()
    return {"ok": True, "promoted": canary.id}


@router.post("/{agent_id}/canary/rollback")
async def rollback_canary(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.rollback_canary',
    )
    rows = (
        await db.execute(
            select(AgentInstance).where(AgentInstance.agent_id == agent_id, AgentInstance.status == "running")
        )
    ).scalars().all()
    canary = next((r for r in rows if (r.extra_data or {}).get("canary")), None)
    if not canary:
        raise HTTPException(400, detail="no canary found")
    canary.status = "stopped"
    prev = next((r for r in rows if r.id != canary.id and r.status == "stopped"), None)
    if prev:
        prev.status = "running"
    await log_audit(db, org_id, "agent.canary.rollback", "agent", user_id=user.id, resource_id=agent_id)
    await db.commit()
    return {"ok": True, "rolled_back": canary.id}


@router.post("/{agent_id}/health/reset")
async def reset_agent_health(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.reset_health',
    )
    from aios.core.agent_health import health_tracker

    health_tracker.reset(agent_id)
    await log_audit(db, org_id, "agent.health.reset", "agent", user_id=user.id, resource_id=agent_id)
    return {"ok": True, "status": health_tracker.get_status(agent_id)}


@router.post("/{agent_id}/stop", response_model=AgentOut)
async def stop_agent(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.stop_agent',
    )
    agent.status = "draft"
    result = await db.execute(
        select(AgentInstance).where(
            AgentInstance.agent_id == agent_id,
            AgentInstance.status == "running",
        )
    )
    for inst in result.scalars():
        inst.status = "stopped"
    await log_audit(db, org_id, "agent.stop", "agent", user_id=user.id, resource_id=agent_id, details={"name": agent.name})
    await db.commit()
    await db.refresh(agent)
    return agent


# ─── Agent Export / Import / Fleet Push ───


@router.get("/{agent_id}/export")
async def export_agent(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Export agent config as JSON — portable across AIOS instances."""
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.export_agent',
    )
    return {
        "name": agent.name,
        "agent_type": agent.agent_type,
        "system_prompt": agent.system_prompt,
        "llm_config": agent.llm_config,
        "tools": agent.tools,
        "memory_config": agent.memory_config,
        "governance_config": agent.governance_config,
    }


@router.post("/import")
async def import_agent(
    body: dict,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Import agent config from exported JSON. Creates new agent on this instance."""
    required = ["name", "llm_config"]
    for field in required:
        if field not in body:
            raise HTTPException(422, f"Missing required field: {field}")

    agent = Agent(
        org_id=org_id,
        name=body["name"],
        agent_type=body.get("agent_type", "custom"),
        system_prompt=body.get("system_prompt", ""),
        llm_config=body["llm_config"],
        tools=body.get("tools", []),
        memory_config=body.get("memory_config", {}),
        governance_config=body.get("governance_config", {}),
        extra_data=body.get("extra_data", {}),
    )
    db.add(agent)
    await db.commit()
    await db.refresh(agent)

    await log_audit(db, org_id, "agent.import", "agent", user_id=user.id, resource_id=agent.id, details={"name": agent.name})
    return agent


@router.post("/{agent_id}/push")
async def push_agent_to_fleet(
    agent_id: str,
    target_instance_ids: list[str] = Body(...),
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Push agent config to remote fleet instances."""
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.push_agent',
    )

    from aios.db.models import RemoteInstance
    results: list[dict[str, object]] = []

    for instance_id in target_instance_ids:
        inst = await db.get(RemoteInstance, instance_id)
        if not inst or inst.org_id != org_id or not inst.is_active:
            results.append({"instance_id": instance_id, "status": "skipped", "reason": "not found or inactive"})
            continue

        try:
            import httpx
            headers = {"Content-Type": "application/json"}
            if inst.api_key:
                headers["Authorization"] = f"Bearer {inst.api_key}"

            export_data = {
                "name": agent.name,
                "agent_type": agent.agent_type,
                "system_prompt": agent.system_prompt,
                "llm_config": agent.llm_config,
                "tools": agent.tools,
                "memory_config": agent.memory_config,
                "governance_config": agent.governance_config,
            }

            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{inst.base_url}/api/agents/import",
                    headers=headers,
                    json=export_data,
                )
                if resp.status_code == 200:
                    results.append({"instance_id": instance_id, "status": "ok"})
                    await log_audit(db, org_id, "agent.push", "agent", user_id=user.id,
                                   resource_id=agent_id, details={"instance": inst.name, "status": "ok"})
                else:
                    results.append({"instance_id": instance_id, "status": "error", "code": resp.status_code})
        except Exception as e:
            results.append({"instance_id": instance_id, "status": "error", "error": str(e)})
            logger.exception("Failed to push agent to instance %s", instance_id)

    return {"results": results}


@router.post("/{agent_id}/spawn")
async def spawn_subagent(
    agent_id: str,
    body: dict = Body(...),
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Spawn an isolated subprocess agent for parallel work."""
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.spawn_subagent',
    )

    task_prompt = body.get("prompt", "")
    if not task_prompt:
        raise HTTPException(400, "prompt is required")

    timeout = body.get("timeout", 120.0)
    # Same effective model convention as conversations._turn_model for an
    # agent-backed turn; this endpoint only spawns by agent_id.
    model = str((agent.llm_config or {}).get("model") or "") or None
    from aios.core.subagent import SubagentSpawnError, subagent_pool
    try:
        result = await subagent_pool.spawn(
            agent_config={
                "id": agent.id,
                "name": agent.name,
                "llm_config": agent.llm_config,
                "system_prompt": agent.system_prompt,
                "tools": agent.tools or [],
                "governance_config": agent.governance_config or {},
                "org_id": agent.org_id,
            },
            task_prompt=task_prompt,
            timeout=timeout,
            user_id=user.id,
            model=model,
        )
    except SubagentSpawnError as exc:
        raise HTTPException(403, str(exc)) from exc
    return {
        "task_id": result.task_id,
        "status": result.status,
        "output": result.output,
        "error": result.error,
        "duration_ms": result.duration_ms,
    }


@router.post("/{agent_id}/skills/reload")
async def reload_agent_skills(
    agent_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Reload project skills for an agent (clears cache and reloads from disk)."""
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.reload_skills',
    )

    project_path = (agent.extra_data or {}).get("project_path")
    if not project_path:
        return {"skills": [], "message": "No project_path configured on agent"}

    # Force reload
    skills = skill_loader.load_skills(project_path, force_reload=True)
    formatted = skill_loader.format_skills_for_context(skills)

    return {
        "skills_count": len(skills),
        "skills": [{"name": s.name, "source": s.source_file, "tags": s.tags} for s in skills],
        "formatted_context": formatted,
    }


@router.get("/{agent_id}/skills")
async def get_agent_skills(
    agent_id: str,
    q: str = Query("", description="Query to filter skills"),
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Get skills relevant to a query (DB + project skills)."""
    agent = await _get_agent_or_404(
        db, agent_id, org_id,
        actor_id=user.id,
        actor_type='human',
        source='agents.api.get_skills',
    )

    from aios.core.skills import skill_store

    # DB skills
    db_skills = await skill_store.list(agent_id=agent_id, q=q)

    # Project skills
    project_path = (agent.extra_data or {}).get("project_path")
    project_skills = skill_loader.get_skills_for_task(q, project_path) if q and project_path else []

    return {
        "db_skills": [{"id": s.id, "name": s.name, "description": s.description, "usage_count": s.usage_count} for s in db_skills],
        "project_skills": [{"name": s.name, "source": s.source_file, "description": s.description, "tags": s.tags} for s in project_skills],
    }


class WorkdayToggle(BaseModel):
    """Master switch for the daily agent board. Org-level, not per agent."""

    enabled: bool


@router.post("/workday/toggle")
async def toggle_workday(
    payload: WorkdayToggle,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    """Start or stop every eligible agent's daily board for this org.

    Org-level and absolute. Per-agent `extra_data["workday"] = false` still
    opts a single agent out while the org is on, but it cannot re-enable an org
    that has been switched off here -- which is what makes this a reliable
    panic button.
    """
    from aios.core.workday import WORKDAY_ENABLED_KEY
    from aios.db.models import Organization

    org = await db.get(Organization, org_id)
    if not org:
        raise HTTPException(404, "Organization not found")

    data = dict(org.extra_data) if isinstance(org.extra_data, dict) else {}
    data[WORKDAY_ENABLED_KEY] = bool(payload.enabled)
    org.extra_data = data
    await db.commit()
    await log_audit(
        db,
        org_id,
        "workday.toggle",
        "organization",
        resource_id=org_id,
        details={"enabled": bool(payload.enabled)},
    )

    return {
        "enabled": bool(payload.enabled),
        "message": "Jornada diária " + ("ativada" if payload.enabled else "desativada"),
    }


@router.get("/workday/status")
async def workday_status(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    """Current switch state, plus how many agents it would actually run.

    The count matters: flipping the switch on with zero eligible agents looks
    like it worked and does nothing, so the UI should be able to say so.
    """
    from sqlalchemy import select

    from aios.core.workday import (
        REACTIVE_AGENT_TYPES,
        WORKDAY_ENABLED_KEY,
        org_workday_enabled,
        should_work_day,
    )
    from aios.db.models import Agent, CrmDeal, Organization

    org = await db.get(Organization, org_id)
    enabled = org_workday_enabled(org)
    agents = (
        await db.execute(select(Agent).where(Agent.org_id == org_id, Agent.status == "active"))
    ).scalars().all()
    eligible = [a for a in agents if should_work_day(a)]

    deals_with_work = 0
    if eligible:
        ids = [a.id for a in eligible]
        rows = (
            await db.execute(
                select(CrmDeal.agent_id).where(
                    CrmDeal.org_id == org_id,
                    CrmDeal.agent_id.in_(ids),
                    CrmDeal.stage.in_(("prospection", "mql", "sql", "opportunity")),
                )
            )
        ).scalars().all()
        deals_with_work = len({r for r in rows if r})

    return {
        "enabled": enabled,
        "eligible_agents": len(eligible),
        "reactive_agents_skipped": len([a for a in agents if (a.agent_type or "") in REACTIVE_AGENT_TYPES]),
        "open_deals_owned": deals_with_work,
        "key": WORKDAY_ENABLED_KEY,
    }


@router.post("/business-setup")
async def business_setup(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    """Stand up the cross-team coordinator and the functions Sales/Support/Data/Dev
    do not cover: Marketing, Customer Success, Finance.

    Idempotent — it checks for what it created last time and only adds what is
    missing, so it is safe to call repeatedly and safe to call on an org that is
    already fully set up. Returns what it created and what it left alone.
    """
    from aios.core.org_bootstrap import ensure_business_setup

    result = await ensure_business_setup(org_id)
    await log_audit(
        db,
        org_id,
        "business.setup",
        "organization",
        resource_id=org_id,
        details={"created_teams": result["created_teams"], "orchestrator": result["orchestrator_created"]},
    )
    return result


@router.get("/business-setup/status")
async def business_setup_status(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    """Which of the business pieces exist, without creating anything."""
    from sqlalchemy import select

    from aios.core.org_bootstrap import BUSINESS_TEAMS, ORCHESTRATOR_MARKER
    from aios.db.models import Agent, Team

    teams = (
        await db.execute(select(Team).where(Team.org_id == org_id))
    ).scalars().all()
    existing = {t.name for t in teams}
    agents = (
        await db.execute(select(Agent).where(Agent.org_id == org_id))
    ).scalars().all()
    orchestrators = [
        a for a in agents
        if (a.extra_data or {}).get("business_setup") == ORCHESTRATOR_MARKER
    ]

    return {
        "orchestrator": bool(orchestrators),
        "orchestrator_agent_id": orchestrators[0].id if orchestrators else None,
        "teams": [
            {
                "key": spec["key"],
                "name": spec["name"],
                "exists": spec["name"] in existing,
            }
            for spec in BUSINESS_TEAMS
        ],
        "team_count": len(teams),
    }
