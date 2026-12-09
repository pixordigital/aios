"""Read-only readiness audit for persisted workflow references."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from aios.db.models import Agent, AutomationTrigger, Workflow, WorkflowNode


def _issue(workflow: Workflow | None, kind: str, message: str, *, node_id=None, trigger_id=None, suggested_action: str, org_id=None) -> dict[str, Any]:
    return {
        "workflow_id": str(workflow.id) if workflow else None,
        "workflow_name": workflow.name if workflow else None,
        "org_id": str(workflow.org_id) if workflow else (str(org_id) if org_id else None),
        "node_id": str(node_id) if node_id else None,
        "trigger_id": str(trigger_id) if trigger_id else None,
        "kind": kind,
        "message": message,
        "suggested_action": suggested_action,
    }


async def audit_workflow_references(db, org_id: str | None = None) -> list[dict[str, Any]]:
    """Return inactive/missing/cross-org references without modifying anything."""
    wf_query = select(Workflow)
    if org_id:
        wf_query = wf_query.where(Workflow.org_id == org_id)
    workflows = (await db.execute(wf_query)).scalars().all()
    workflows_by_id = {wf.id: wf for wf in workflows}
    if not workflows_by_id:
        return []

    workflow_ids = list(workflows_by_id)
    nodes = (
        await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id.in_(workflow_ids)))
    ).scalars().all()
    triggers = (
        await db.execute(select(AutomationTrigger).where(AutomationTrigger.workflow_id.in_(workflow_ids)))
    ).scalars().all()

    agent_ids = sorted({str(n.agent_id) for n in nodes if n.agent_id})
    agents_by_id: dict[str, Agent] = {}
    if agent_ids:
        agents_by_id = {
            str(agent.id): agent
            for agent in (await db.execute(select(Agent).where(Agent.id.in_(agent_ids)))).scalars().all()
        }

    try:
        import aios.tools  # noqa: F401 - register built-ins
        from aios.tools.registry import TOOL_REGISTRY

        registered_tools = set(TOOL_REGISTRY)
    except Exception:
        registered_tools = set()

    issues: list[dict[str, Any]] = []
    for node in nodes:
        wf = workflows_by_id.get(node.workflow_id)
        if node.agent_id:
            agent_id = str(node.agent_id)
            agent = agents_by_id.get(agent_id)
            if agent is None:
                issues.append(_issue(wf, "agent_missing", f"agent {agent_id} not found", node_id=node.id, suggested_action="Remove the node or repoint agent_id to an active in-org agent."))
            else:
                if agent.status != "active":
                    issues.append(_issue(wf, "agent_inactive", f"agent {agent_id} has status {agent.status!r}", node_id=node.id, suggested_action="Activate/verify the agent, remove the node, or repoint agent_id."))
                if wf and str(agent.org_id or "") != str(wf.org_id or ""):
                    issues.append(_issue(wf, "agent_cross_org", f"agent {agent_id} belongs to another organization", node_id=node.id, suggested_action="Repoint to an active agent in this organization or remove the node."))
        if node.tool_name and node.tool_name not in registered_tools:
            issues.append(_issue(wf, "tool_unknown", f"tool {node.tool_name!r} is not registered", node_id=node.id, suggested_action="Replace the tool, register it, or remove the node."))

    triggers_by_workflow: dict[str, list[AutomationTrigger]] = {}
    for trigger in triggers:
        triggers_by_workflow.setdefault(str(trigger.workflow_id), []).append(trigger)
        wf = workflows_by_id.get(trigger.workflow_id)
        if wf and str(trigger.org_id or "") != str(wf.org_id or ""):
            issues.append(_issue(wf, "trigger_cross_org", "trigger org_id differs from workflow org_id", trigger_id=trigger.id, suggested_action="Remove the trigger or recreate it inside the workflow organization."))
        if not trigger.is_active:
            continue
        if wf is None or wf.status != "active":
            issues.append(_issue(wf, "workflow_not_active", f"active trigger but workflow status is {wf.status if wf else 'missing'!r}", trigger_id=trigger.id, suggested_action="Set workflow status=active after verification, disable the trigger, or archive it."))
        if trigger.type == "cron":
            expression = (trigger.cron_expr or "").strip()
            if not expression:
                issues.append(_issue(wf, "cron_missing", "active cron trigger has no expression", trigger_id=trigger.id, suggested_action="Set a valid cron expression or disable the trigger."))
            else:
                try:
                    from croniter import croniter

                    if not croniter.is_valid(expression):
                        issues.append(_issue(wf, "cron_invalid", f"invalid cron expression {expression!r}", trigger_id=trigger.id, suggested_action="Fix the cron expression or disable the trigger."))
                except ImportError:
                    issues.append(_issue(wf, "cron_unchecked", "croniter is not installed", trigger_id=trigger.id, suggested_action="Install croniter before relying on scheduled automations."))
        elif trigger.type == "event" and not (trigger.event_type or "").strip():
            issues.append(_issue(wf, "event_missing", "active event trigger has no event_type", trigger_id=trigger.id, suggested_action="Set event_type or disable the trigger."))

    return issues
