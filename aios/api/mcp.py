import logging

from fastapi import APIRouter, Depends
from sqlalchemy import select

from aios.core.approval_evidence import verify_and_consume_approval
from aios.core.audit import log_audit
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import Tool
from .deps import get_current_user, get_org_id
from .tool_shared import approval_tool_args_match, tool_actor_context

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


@router.get("/manifest")
async def mcp_manifest(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    rows = (
        (
            await db.execute(
                select(Tool).where(Tool.org_id == org_id, Tool.status == "active")
            )
        )
        .scalars()
        .all()
    )
    tools = []
    for t in rows:
        tools.append(
            {
                "name": t.name,
                "description": t.description,
                "inputSchema": t.input_schema or {"type": "object", "properties": {}},
            }
        )
    return {"protocol": "mcp/1.0", "tools": tools, "org_id": org_id}


@router.post("/call")
async def mcp_call(
    body: dict,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    import json

    from aios.core.tools import ToolEngine

    name = body.get("name") or body.get("tool")
    args = body.get("arguments") or body.get("args") or {}
    approval_action_id = body.get("approval_action_id")
    if not name:
        return {"ok": False, "error": "name required"}
    tool = (
        (await db.execute(select(Tool).where(Tool.org_id == org_id, Tool.name == name)))
        .scalars()
        .first()
    )
    if not tool:
        return {"ok": False, "error": "tool not found in org"}
    if tool.code_reference and tool.code_reference.startswith("code:"):
        from aios.tools.dynamic import register_dynamic_tool

        register_dynamic_tool(
            tool.name, tool.description, tool.code_reference[5:], tool.input_schema
        )
    actor = await tool_actor_context(db, user)
    eng = ToolEngine([name], org_id=org_id, **actor)
    try:
        out = await eng.execute(name, json.dumps(args))
        return {"ok": True, "output": out}
    except Exception as e:
        logger.exception("MCP tool call failed org=%s tool=%s", org_id, name)
        msg = str(e)
        if "HITL/action policy" in msg or "requires approval" in msg:
            if not approval_action_id:
                return {"ok": False, "error": msg, "requires_approval": True}
            approval = await verify_and_consume_approval(
                db,
                org_id=str(org_id),
                approval_action_id=str(approval_action_id),
                expected_tool_name=str(name),
                args_match=lambda tool_args: approval_tool_args_match(tool_name=str(name), args=args, tool_args=tool_args),
                proof_args=args,
            )
            audit_details = {
                "reason": msg,
                "tool_name": str(name),
                "approval_action_id": approval_action_id,
                **dict(approval.details),
            }
            if not approval.ok:
                await log_audit(
                    db, org_id, "mcp.call.blocked", "tool",
                    user_id=getattr(user, "id", None),
                    resource_id=str(getattr(tool, "id", "") or name),
                    details=audit_details,
                )
                await db.commit()
                return {"ok": False, "error": msg, "requires_approval": True, "approval_reason": approval.reason}
            await log_audit(
                db, org_id, "mcp.call.approval_consumed", "tool",
                user_id=getattr(user, "id", None),
                resource_id=str(getattr(tool, "id", "") or name),
                details=audit_details,
            )
            await db.commit()
            try:
                out = await eng.execute(name, json.dumps(args), approval_proof=approval.proof)
                return {"ok": True, "output": out}
            except Exception as e2:
                logger.exception("MCP approved tool call failed org=%s tool=%s", org_id, name)
                return {"ok": False, "error": str(e2)}
        return {"ok": False, "error": "Tool execution failed"}


@router.get("/a2a/agents")
async def a2a_agents(
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    from sqlalchemy import select

    from aios.db.models import Agent

    rows = (
        (
            await db.execute(
                select(Agent).where(Agent.org_id == org_id, Agent.status == "active")
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": a.id,
            "name": a.name,
            "agent_type": a.agent_type,
            "description": a.system_prompt[:200],
            "url": f"/api/agents/{a.id}",
        }
        for a in rows
    ]
