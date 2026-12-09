import json
import logging
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from aios.db.backend import get_db_backend, DatabaseBackend
from aios.db.models import Workflow, WorkflowNode, WorkflowRun, Agent
from aios.schemas import BaseModel, PageResponse

logger = logging.getLogger(__name__)
from .deps import get_current_user, get_org_id, verify_org_access_async

router = APIRouter(prefix="/api/workflows", tags=["workflows"])


def _require_role(user, allowed: list[str]):
    if user.role not in allowed and user.role != "superadmin":
        from fastapi import HTTPException as _HE

        raise _HE(403, f"role {user.role} not allowed, need {allowed}")


async def _require_active_agent(db: DatabaseBackend, org_id: str, agent_id: str) -> Agent:
    ag = await db.get(Agent, agent_id)
    if not ag or ag.org_id != org_id:
        raise HTTPException(400, detail="agent not found in org")
    if ag.status != "active":
        raise HTTPException(409, detail=f"agent {ag.name} is not active")
    return ag


WORKFLOW_STATUSES = {"draft", "active", "archived"}


def _validate_workflow_status(status: str) -> str:
    value = (status or "").strip().lower()
    if value not in WORKFLOW_STATUSES:
        raise HTTPException(400, detail=f"status must be one of {sorted(WORKFLOW_STATUSES)}")
    return value


class WorkflowCreate(BaseModel):
    name: str
    description: str = ""
    timeout_seconds: int = 120
    entry_node_id: str | None = None
    status: str | None = None


class WorkflowOut(BaseModel):
    id: str
    name: str
    description: str
    status: str
    timeout_seconds: int
    entry_node_id: str | None
    org_id: str
    created_at: datetime | str | None = None
    model_config = {"from_attributes": True}


class NodeCreate(BaseModel):
    label: str = ""
    agent_id: str | None = None
    tool_name: str | None = None
    tool_args: dict = {}
    depends_on: list[str] = []
    condition: str | None = None
    output_key: str = "result"
    timeout_seconds: int = 60
    position: dict = {}
    on_failure: str = "fail"
    retry_count: int = 0
    node_type: str | None = None


@router.post("", response_model=WorkflowOut)
async def create_workflow(
    body: WorkflowCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    _require_role(user, ["admin", "org_admin"])
    # per-agent quota check (bypass em internal_mode)
    from aios.config import settings
    from aios.db.models import Organization

    org = await db.get(Organization, org_id)
    plan = org.extra_data.get("plan", "free") if org else "free"
    if not settings.internal_mode and plan not in ("unlimited", "enterprise") and plan != "pro":
        existing = (
            (await db.execute(select(Workflow).where(Workflow.org_id == org_id)))
            .scalars()
            .all()
        )
        if len(existing) >= 20:
            raise HTTPException(403, detail="Workflow quota exceeded for plan")
    wf = Workflow(
        org_id=org_id,
        name=body.name,
        description=body.description,
        timeout_seconds=body.timeout_seconds,
        entry_node_id=body.entry_node_id,
        status=_validate_workflow_status(body.status or "draft"),
    )
    db.add(wf)
    await db.commit()
    await db.refresh(wf)
    return wf


@router.get("", response_model=PageResponse[WorkflowOut])
async def list_workflows(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    items = (await db.execute(
        select(Workflow)
        .where(Workflow.org_id == org_id)
        .order_by(Workflow.created_at.desc())
        .limit(limit + 1)
        .offset(offset)
    )).scalars().all()
    has_more = len(items) > limit
    if has_more:
        items = items[:limit]
    next_cursor = str(offset + limit) if has_more else None
    total = (await db.execute(
        select(__import__('sqlalchemy').func.count(Workflow.id)).where(Workflow.org_id == org_id)
    )).scalar()
    return PageResponse(items=items, next_cursor=next_cursor, has_more=has_more, total=total)


@router.get("/{wf_id}")
async def get_workflow(
    wf_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    wf = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        source="workflows.api.get_workflow",
        payload={"workflow_id": str(wf_id)},
    )
    return {
        "id": wf.id,
        "name": wf.name,
        "description": wf.description,
        "status": wf.status,
        "timeout_seconds": wf.timeout_seconds,
        "entry_node_id": wf.entry_node_id,
        "org_id": wf.org_id,
        "nodes": [
            {
                "id": n.id,
                "label": n.label,
                "agent_id": n.agent_id,
                "tool_name": n.tool_name,
                "tool_args": n.tool_args,
                "depends_on": n.depends_on,
                "condition": n.condition,
                "output_key": n.output_key,
                "timeout_seconds": n.timeout_seconds,
                "on_failure": n.on_failure or "fail",
                "retry_count": n.retry_count or 0,
                "position": n.position,
            }
            for n in wf.nodes
        ],
    }


@router.put("/{wf_id}", response_model=WorkflowOut)
async def update_workflow(
    wf_id: str,
    body: WorkflowCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    wf = await db.get(Workflow, wf_id)
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.update_workflow",
        payload={"workflow_id": str(wf_id)},
    )
    wf.name = body.name
    wf.description = body.description
    wf.timeout_seconds = body.timeout_seconds
    if body.entry_node_id:
        wf.entry_node_id = body.entry_node_id
    if body.status is not None:
        wf.status = _validate_workflow_status(body.status)
    await db.commit()
    await db.refresh(wf)
    return wf


class WorkflowPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    timeout_seconds: int | None = None
    entry_node_id: str | None = None
    status: str | None = None
    nodes: list[dict] | None = None


@router.patch("/{wf_id}")
async def patch_workflow(
    wf_id: str,
    body: WorkflowPatch,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    wf = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.patch_workflow",
        payload={"workflow_id": str(wf_id)},
    )
    _require_role(user, ["admin", "org_admin"])
    if body.name is not None:
        wf.name = body.name
    if body.description is not None:
        wf.description = body.description
    if body.timeout_seconds is not None:
        wf.timeout_seconds = body.timeout_seconds
    if body.entry_node_id is not None:
        wf.entry_node_id = body.entry_node_id
    if body.status is not None:
        wf.status = _validate_workflow_status(body.status)
    if body.nodes is not None:
        existing = {n.id: n for n in wf.nodes}
        incoming_ids = set()
        for nd in body.nodes:
            nid = nd.get("id")
            # generate if missing or temp id
            is_temp = not nid or nid.startswith("n_") or nid not in existing
            if is_temp and nid and nid.startswith("n_"):
                # create with new uuid but keep mapping for depends_on later
                pass
            if nid and nid in existing:
                n = existing[nid]
                n.label = nd.get("label", n.label)
                n.tool_name = nd.get("tool_name", n.tool_name)
                n.tool_args = nd.get("tool_args", n.tool_args or {})
                n.depends_on = nd.get("depends_on", n.depends_on or [])
                n.position = nd.get("position", n.position or {})
                n.condition = nd.get("condition", n.condition)
                n.output_key = nd.get("output_key", n.output_key)
                if "agent_id" in nd:
                    n.agent_id = nd.get("agent_id")
                    if n.agent_id:
                        await _require_active_agent(db, org_id, n.agent_id)
                n.timeout_seconds = nd.get("timeout_seconds", n.timeout_seconds)
                n.on_failure = nd.get("on_failure", n.on_failure or "fail")
                n.retry_count = nd.get("retry_count", n.retry_count or 0)
                incoming_ids.add(nid)
            else:
                # create new node — honour provided id if looks like uuid else generate
                import uuid as _uuid
                new_id = nid if nid and len(nid) >= 8 and not nid.startswith("n_") else str(_uuid.uuid4())
                # avoid collision
                if new_id in existing or new_id in incoming_ids:
                    new_id = str(_uuid.uuid4())
                agent_id = nd.get("agent_id")
                if agent_id:
                    await _require_active_agent(db, org_id, agent_id)
                node = WorkflowNode(
                    id=new_id,
                    workflow_id=wf_id,
                    label=nd.get("label", ""),
                    agent_id=agent_id,
                    tool_name=nd.get("tool_name"),
                    tool_args=nd.get("tool_args", {}),
                    depends_on=nd.get("depends_on", []),
                    condition=nd.get("condition"),
                    output_key=nd.get("output_key", "result"),
                    timeout_seconds=nd.get("timeout_seconds", 60),
                    position=nd.get("position", {}),
                    on_failure=nd.get("on_failure", "fail"),
                    retry_count=nd.get("retry_count", 0),
                )
                db.add(node)
                # map temp id to real id for depends_on fixup
                if nid and nid.startswith("n_"):
                    nd["_real_id"] = new_id
                incoming_ids.add(new_id)
        # fixup depends_on that referenced temp ids
        temp_map = {nd.get("id"): nd.get("_real_id") for nd in body.nodes if nd.get("_real_id")}
        if temp_map:
            for n in list(existing.values()) + [x for x in (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf_id))).scalars().all()]:
                if n.depends_on:
                    n.depends_on = [temp_map.get(d, d) for d in n.depends_on]
        # delete nodes not in incoming (explicit sync)
        for nid, node in list(existing.items()):
            if nid not in incoming_ids:
                await db.delete(node)
        # cycle check
        all_nodes = (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf_id))).scalars().all()
        # include newly added not yet flushed? flush first
        await db.flush()
        all_nodes = (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf_id))).scalars().all()
        vis, stack = set(), set()
        def dfs(nid):
            if nid in stack:
                return True
            if nid in vis:
                return False
            vis.add(nid); stack.add(nid)
            n = next((x for x in all_nodes if x.id==nid), None)
            if n:
                for d in n.depends_on or []:
                    if dfs(d):
                        return True
            stack.remove(nid); return False
        for n in all_nodes:
            if dfs(n.id):
                await db.rollback()
                raise HTTPException(400, detail="cycle detected")
    await db.commit()
    await db.refresh(wf)
    # reload nodes
    wf2 = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
    if not wf2:
        raise HTTPException(404, "workflow not found")
    return {
        "id": wf2.id,
        "name": wf2.name,
        "description": wf2.description,
        "status": wf2.status,
        "timeout_seconds": wf2.timeout_seconds,
        "entry_node_id": wf2.entry_node_id,
        "org_id": wf2.org_id,
        "nodes": [{"id": n.id, "label": n.label, "tool_name": n.tool_name, "tool_args": n.tool_args, "depends_on": n.depends_on, "position": n.position} for n in wf2.nodes],
    }


@router.delete("/{wf_id}")
async def delete_workflow(
    wf_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    wf = await db.get(Workflow, wf_id)
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.delete_workflow",
        payload={"workflow_id": str(wf_id)},
    )
    await db.delete(wf)
    await db.commit()
    return {"ok": True}


@router.post("/{wf_id}/nodes")
async def add_node(
    wf_id: str,
    body: NodeCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    wf = await db.get(Workflow, wf_id)
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.add_node",
        payload={"workflow_id": str(wf_id)},
    )
    _require_role(user, ["admin", "org_admin"])
    if body.agent_id:
        ag = await _require_active_agent(db, org_id, body.agent_id)
        from aios.core.agent_health import health_tracker

        if not health_tracker.is_available(ag.id):
            raise HTTPException(
                409, detail=f"agent {ag.name} is stopped (circuit breaker open)"
            )
    if body.tool_name:
        from aios.db.models import Tool

        t = (
            (
                await db.execute(
                    select(Tool).where(
                        Tool.org_id == org_id, Tool.name == body.tool_name
                    )
                )
            )
            .scalars()
            .first()
        )
        if t and t.status != "active":
            raise HTTPException(409, detail=f"tool {body.tool_name} is not active")
        if t and t.input_schema:
            req = t.input_schema.get("required") or []
            for r in req:
                if r not in (body.tool_args or {}):
                    raise HTTPException(
                        400, detail=f"tool {body.tool_name} missing required arg: {r}"
                    )
            try:
                import jsonschema

                jsonschema.validate(body.tool_args or {}, t.input_schema)
            except ImportError:
                pass
            except Exception as e:
                raise HTTPException(400, detail=f"tool args invalid: {e}")
    existing_nodes = (
        (
            await db.execute(
                select(WorkflowNode).where(WorkflowNode.workflow_id == wf_id)
            )
        )
        .scalars()
        .all()
    )
    if body.tool_name and not body.agent_id and not body.tool_name.strip():
        raise HTTPException(400, detail="tool_name required if agent not set")
    for dep in body.depends_on or []:
        if dep not in {n.id for n in existing_nodes}:
            raise HTTPException(400, detail=f"depends_on {dep} not found")
        if dep == "new":
            raise HTTPException(400, detail="self-dependency not allowed")
    node = WorkflowNode(
        workflow_id=wf_id,
        label=body.label,
        agent_id=body.agent_id,
        tool_name=body.tool_name,
        tool_args=body.tool_args,
        depends_on=body.depends_on,
        condition=body.condition,
        output_key=body.output_key,
        timeout_seconds=body.timeout_seconds,
        position=body.position,
        on_failure=body.on_failure,
        retry_count=body.retry_count,
    )
    db.add(node)
    await db.flush()
    # dfs cycle detect
    nodes = list(existing_nodes) + [node]
    vis, stack = set(), set()

    def dfs(nid):
        if nid in stack:
            return True
        if nid in vis:
            return False
        vis.add(nid)
        stack.add(nid)
        n = next((x for x in nodes if x.id == nid), None)
        if n:
            for d in n.depends_on or []:
                if dfs(d):
                    return True
        stack.remove(nid)
        return False

    for n in nodes:
        if dfs(n.id):
            await db.rollback()
            raise HTTPException(400, detail="cycle detected")
    await db.commit()
    await db.refresh(node)
    return {
        "id": node.id,
        "label": node.label,
        "agent_id": node.agent_id,
        "tool_name": node.tool_name,
    }


@router.delete("/{wf_id}/nodes/{node_id}")
async def delete_node(
    wf_id: str,
    node_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    wf = await db.get(Workflow, wf_id)
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.delete_node",
        payload={"workflow_id": str(wf_id), "node_id": str(node_id)},
    )
    node = await db.get(WorkflowNode, node_id)
    if not node or node.workflow_id != wf_id:
        if node is not None and str(node.workflow_id) != str(wf_id):
            node_wf = await db.get(Workflow, node.workflow_id)
            await verify_org_access_async(
                org_id,
                node_wf,
                db=db,
                actor_id=str(getattr(user, "id", "") or "") or None,
                actor_type="human",
                source="workflows.api.delete_node.node_workflow",
                payload={"workflow_id": str(wf_id), "node_id": str(node_id)},
            )
        raise HTTPException(404)
    await db.delete(node)
    await db.commit()
    return {"ok": True}


@router.post("/{wf_id}/run")
async def run_workflow(
    wf_id: str,
    body: dict = {},
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    wf = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.run_workflow",
        payload={"workflow_id": str(wf_id)},
    )
    if not wf.nodes:
        raise HTTPException(400, detail="workflow has no nodes")
    if wf.status == "archived":
        raise HTTPException(409, detail="workflow is archived")
    initial_input = body.get("input") or body.get("message") or ""
    conversation_id = body.get("conversation_id")
    async_mode = body.get("async") if "async" in body else body.get("background", True)
    if async_mode is None:
        async_mode = True
    if isinstance(async_mode, str):
        async_mode = async_mode.lower() not in ("false", "0", "no")
    from aios.core.workflow import WorkflowDef, WorkflowNode as WNode, WorkflowEngine
    wdef = WorkflowDef(
        id=wf.id, name=wf.name, timeout=wf.timeout_seconds, entry_node=wf.entry_node_id
    )
    for n in wf.nodes:
        wdef.nodes[n.id] = WNode(
            id=n.id,
            agent_id=n.agent_id,
            tool_name=n.tool_name,
            tool_args=n.tool_args or {},
            depends_on=n.depends_on or [],
            condition=n.condition,
            output_key=n.output_key,
            timeout=n.timeout_seconds, on_failure=n.on_failure or "fail", retry_count=n.retry_count or 0,
        )
    run = WorkflowRun(
        workflow_id=wf.id,
        org_id=org_id,
        conversation_id=conversation_id,
        status="pending",
        inputs={"input": initial_input},
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    if async_mode:
        try:
            from aios.tasks.queue import enqueue_job

            await enqueue_job(
                "aios.tasks.jobs.workflow_run_job",
                {"workflow_id": wf_id, "run_id": run.id},
            )
            run.status = "running"
            await db.commit()
            return {"run_id": run.id, "status": "running", "async": True}
        except Exception:
            # The queue is down, so the run executes inline in this request.
            # That is the recovery path, not a silent choice: without this log
            # a saturated queue looks identical to a healthy one, and a long
            # workflow can outlive the HTTP timeout with no trace of why.
            logger.exception("workflow run %s: async enqueue failed, running inline", run.id)
    engine = WorkflowEngine()
    try:
        run.status = "running"
        await db.commit()
        result = await engine.run(wdef, conversation_id or run.id, initial_input)
        run.status = "done" if result.ok() else "failed"
        run.outputs = result.outputs
        run.node_status = result.node_status
        if result.errors:
            run.error = str(result.errors)[:4000]
        await db.commit()
        return {
            "run_id": run.id,
            "status": run.status,
            "outputs": run.outputs,
            "node_status": run.node_status,
            "errors": result.errors,
        }
    except Exception as e:
        run.status = "failed"
        run.error = str(e)[:4000]
        await db.commit()
        raise HTTPException(500, detail=str(e))


@router.get("/{wf_id}/runs/{run_id}")
async def get_run(
    wf_id: str,
    run_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    run = await db.get(WorkflowRun, run_id)
    await verify_org_access_async(
        org_id,
        run,
        db=db,
        source="workflows.api.get_run",
        payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
    )
    if run.workflow_id != wf_id:
        wf = await db.get(Workflow, wf_id)
        await verify_org_access_async(
            org_id,
            wf,
            db=db,
            source="workflows.api.get_run.workflow",
            payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
        )
        raise HTTPException(404)
    return run


@router.get("/{wf_id}/runs")
async def list_runs(
    wf_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    limit: int = Query(20, ge=1, le=100),
):
    res = await db.execute(
        select(WorkflowRun)
        .where(WorkflowRun.workflow_id == wf_id, WorkflowRun.org_id == org_id)
        .order_by(WorkflowRun.created_at.desc())
        .limit(limit)
    )
    return res.scalars().all()


@router.post("/{wf_id}/eval")
async def eval_workflow_run(
    wf_id: str,
    body: dict,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    from aios.core.rubric import rubric_manager
    from aios.core.providers import get_provider

    wf = await db.get(Workflow, wf_id)
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.eval_workflow_run",
        payload={"workflow_id": str(wf_id)},
    )
    run_id = body.get("run_id")
    rubric_id = body.get("rubric_id")
    if not run_id or not rubric_id:
        raise HTTPException(400, detail="run_id and rubric_id required")
    run = await db.get(WorkflowRun, run_id)
    await verify_org_access_async(
        org_id,
        run,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.eval_workflow_run",
        payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
    )
    if run.workflow_id != wf_id:
        wf_m = await db.get(Workflow, wf_id)
        await verify_org_access_async(
            org_id,
            wf_m,
            db=db,
            actor_id=str(getattr(user, "id", "") or "") or None,
            actor_type="human",
            source="workflows.api.eval_workflow_run.workflow",
            payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
        )
        raise HTTPException(404, detail="run not found")
    output = json.dumps(run.outputs) if run.outputs else run.error or ""
    llm = get_provider("openai/gpt-4o-mini")
    scored = await rubric_manager.score_response(
        rubric_id, output[:4000], llm_provider=llm
    )
    run.extra_data = {**(run.extra_data or {}), "eval": scored}
    await db.commit()
    return scored


@router.post("/{wf_id}/resume/{run_id}")
async def resume_run(
    wf_id: str,
    run_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    orig = await db.get(WorkflowRun, run_id)
    await verify_org_access_async(
        org_id,
        orig,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.resume_run",
        payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
    )
    if orig.workflow_id != wf_id:
        wf_m = await db.get(Workflow, wf_id)
        await verify_org_access_async(
            org_id,
            wf_m,
            db=db,
            actor_id=str(getattr(user, "id", "") or "") or None,
            actor_type="human",
            source="workflows.api.resume_run.workflow",
            payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
        )
        raise HTTPException(404)
    if orig.status == "done":
        return {"run_id": orig.id, "status": "done", "outputs": orig.outputs}
    from aios.core.workflow import (
        WorkflowDef,
        WorkflowEngine,
        WorkflowLeaseError,
        WorkflowNode as WNode,
    )
    from sqlalchemy.orm import selectinload

    wf = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.resume_run",
        payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
    )
    wdef = WorkflowDef(id=wf.id, name=wf.name, timeout=wf.timeout_seconds, entry_node=wf.entry_node_id)
    for n in wf.nodes:
        wdef.nodes[n.id] = WNode(
            id=n.id,
            agent_id=n.agent_id,
            tool_name=n.tool_name,
            tool_args=n.tool_args or {},
            depends_on=n.depends_on or [],
            condition=n.condition,
            output_key=n.output_key,
            timeout=n.timeout_seconds, on_failure=n.on_failure or "fail", retry_count=n.retry_count or 0,
        )
    orig.status = "running"
    await db.commit()
    eng = WorkflowEngine()
    try:
        res = await eng.run(
            wdef,
            orig.conversation_id or orig.id,
            (orig.inputs or {}).get("input", ""),
            resume_outputs=dict(orig.outputs or {}),
            resume_status=dict(orig.node_status or {}),
            require_lease=True,
        )
    except WorkflowLeaseError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    orig.status = "done" if res.ok() else "failed"
    orig.outputs = res.outputs
    orig.node_status = res.node_status
    if res.errors:
        orig.error = str(res.errors)[:4000]
    await db.commit()
    return {"run_id": orig.id, "status": orig.status, "outputs": orig.outputs}


@router.get("/{wf_id}/export")
async def export_workflow(wf_id: str, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id)):
    from sqlalchemy.orm import selectinload
    wf = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
    await verify_org_access_async(
        org_id,
        wf,
        db=db,
        source="workflows.api.export_workflow",
        payload={"workflow_id": str(wf_id)},
    )
    from aios.db.models import AutomationTrigger
    trigs = (await db.execute(select(AutomationTrigger).where(AutomationTrigger.workflow_id==wf_id))).scalars().all()
    return {"workflow": {"id": wf.id, "name": wf.name, "description": wf.description, "timeout_seconds": wf.timeout_seconds, "entry_node_id": wf.entry_node_id, "nodes": [{"label": n.label, "agent_id": n.agent_id, "tool_name": n.tool_name, "tool_args": n.tool_args, "depends_on": n.depends_on, "condition": n.condition, "output_key": n.output_key, "timeout_seconds": n.timeout_seconds, "position": n.position, "on_failure": n.on_failure, "retry_count": n.retry_count} for n in wf.nodes]}, "triggers": [{"type": t.type, "name": t.name, "config": t.config, "cron_expr": t.cron_expr, "event_type": t.event_type} for t in trigs]}


@router.post("/import")
async def import_workflow(body: dict, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    _require_role(user, ["admin","org_admin"])
    data = body.get("workflow") or body
    name = data.get("name", "Imported")
    wf = Workflow(org_id=org_id, name=name, description=data.get("description",""), timeout_seconds=data.get("timeout_seconds",120), entry_node_id=data.get("entry_node_id"))
    db.add(wf)
    await db.flush()
    id_map = {}
    for nd in data.get("nodes") or []:
        node = __import__('aios.db.models', fromlist=['WorkflowNode']).WorkflowNode(workflow_id=wf.id, label=nd.get("label",""), tool_name=nd.get("tool_name"), tool_args=nd.get("tool_args",{}), depends_on=[], condition=nd.get("condition"), output_key=nd.get("output_key","result"), timeout_seconds=nd.get("timeout_seconds",60), position=nd.get("position",{}), on_failure=nd.get("on_failure","fail"), retry_count=nd.get("retry_count",0))
        if nd.get("agent_id"):
            node.agent_id = nd.get("agent_id")
            await _require_active_agent(db, org_id, node.agent_id)
        db.add(node)
        await db.flush()
        id_map[nd.get("id","")] = node.id
    # fix depends_on with new ids if original had ids
    for nd, node in zip(data.get("nodes") or [], (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf.id))).scalars().all()):
        new_deps = [id_map.get(d, d) for d in (nd.get("depends_on") or [])]
        node.depends_on = new_deps
    await db.commit()
    await db.refresh(wf)
    return {"id": wf.id, "name": wf.name}


@router.post("/{wf_id}/replay/{run_id}")
async def replay_run(
    wf_id: str,
    run_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    orig = await db.get(WorkflowRun, run_id)
    await verify_org_access_async(
        org_id,
        orig,
        db=db,
        actor_id=str(getattr(user, "id", "") or "") or None,
        actor_type="human",
        source="workflows.api.replay_run",
        payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
    )
    if orig.workflow_id != wf_id:
        wf_m = await db.get(Workflow, wf_id)
        await verify_org_access_async(
            org_id,
            wf_m,
            db=db,
            actor_id=str(getattr(user, "id", "") or "") or None,
            actor_type="human",
            source="workflows.api.replay_run.workflow",
            payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
        )
        raise HTTPException(404)
    new_run = WorkflowRun(
        workflow_id=wf_id,
        org_id=org_id,
        conversation_id=orig.conversation_id,
        status="pending",
        inputs=dict(orig.inputs or {}),
    )
    db.add(new_run)
    await db.commit()
    await db.refresh(new_run)
    try:
        from aios.tasks.queue import enqueue_job

        await enqueue_job(
            "aios.tasks.jobs.workflow_run_job",
            {"workflow_id": wf_id, "run_id": new_run.id},
        )
    except Exception:
        from aios.core.workflow import (
            WorkflowDef,
            WorkflowNode as WNode,
            WorkflowEngine,
        )
        from sqlalchemy.orm import selectinload

        wf = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
        await verify_org_access_async(
            org_id,
            wf,
            db=db,
            actor_id=str(getattr(user, "id", "") or "") or None,
            actor_type="human",
            source="workflows.api.replay_run",
            payload={"workflow_id": str(wf_id), "run_id": str(run_id)},
        )
        wdef = WorkflowDef(
            id=wf.id,
            name=wf.name,
            timeout=wf.timeout_seconds,
            entry_node=wf.entry_node_id,
        )
        for n in wf.nodes:
            wdef.nodes[n.id] = WNode(
                id=n.id,
                agent_id=n.agent_id,
                tool_name=n.tool_name,
                tool_args=n.tool_args or {},
                depends_on=n.depends_on or [],
                condition=n.condition,
                output_key=n.output_key,
                timeout=n.timeout_seconds, on_failure=n.on_failure or "fail", retry_count=n.retry_count or 0,
            )
        eng = WorkflowEngine()
        res = await eng.run(
            wdef,
            new_run.conversation_id or new_run.id,
            (new_run.inputs or {}).get("input", ""),
        )
        new_run.status = "done" if res.ok() else "failed"
        new_run.outputs = res.outputs
        new_run.node_status = res.node_status
        await db.commit()
    return {"new_run_id": new_run.id, "status": new_run.status}
