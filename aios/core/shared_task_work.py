"""OCP shared-task work loop: ready task -> assigned agent -> review/blocked.

OCP (`aios/governance/ocp.py`) owns the registry and transitions; this module is
the missing work link. Deterministic code claims the task and owns every state
change. The agent only produces a deliverable — HITL stays inside its runtime,
and anything it cannot do goes back to the human coordinator as `blocked`.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone

from sqlalchemy import select, update

from aios.db.models import Agent, AgentKnowledge, Conversation, Message
from aios.governance.ocp import (
    AuthorityGrant,
    DepartmentMember,
    SharedTask,
    authorize,
    grant_is_valid,
    record_org_event,
    transition_task,
)

logger = logging.getLogger(__name__)

HITL_MARKER = "⏸️ [HITL]"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def resolve_agent(db, task: SharedTask) -> Agent | None:
    """Only an active agent in this org may take a task. Humans keep their own."""
    if task.owner_type == "human":
        return None
    if task.owner_id:
        agent = await db.get(Agent, task.owner_id)
        if agent and agent.org_id == task.org_id and agent.status == "active":
            return agent
        return None
    if task.responsible_department_id:
        members = (await db.execute(
            select(DepartmentMember).where(
                DepartmentMember.org_id == task.org_id,
                DepartmentMember.department_id == task.responsible_department_id,
                DepartmentMember.member_type == "agent",
                DepartmentMember.is_active == True,  # noqa: E712
            )
        )).scalars().all()
        # Managers coordinate; prefer a worker for the actual deliverable.
        for member in sorted(members, key=lambda m: m.is_manager):
            agent = await db.get(Agent, member.agent_id)
            if agent and agent.org_id == task.org_id and agent.status == "active":
                return agent
    return None


async def may_work(db, task: SharedTask, agent: Agent) -> tuple[bool, str]:
    """Fail closed: an agent needs a valid `task:transition` grant to work."""
    rows = (await db.execute(
        select(AuthorityGrant).where(
            AuthorityGrant.org_id == task.org_id,
            AuthorityGrant.subject_type == "agent",
            AuthorityGrant.subject_id == agent.id,
        )
    )).scalars().all()
    active = [g for g in rows if grant_is_valid(g, _now())]
    if not active:
        return False, "no valid task:transition grant"
    return authorize(
        active, "task:transition", resource_type="task", resource_id=task.id, now=_now()
    )


async def load_org_context(db, task: SharedTask, agent: Agent, limit: int = 3) -> list[str]:
    """Curated org-pack docs the agent may see. Agent scope beats org scope."""
    rows = (await db.execute(
        select(AgentKnowledge).where(
            AgentKnowledge.org_id == task.org_id,
            AgentKnowledge.knowledge_type == "internal_document",
        )
    )).scalars().all()
    agent_docs, org_docs = [], []
    for row in rows:
        meta = row.extra_data if isinstance(row.extra_data, dict) else {}
        if meta.get("kind") != "internal_document":
            continue
        scope = str(meta.get("scope") or "")
        if scope == "agent":
            if str(meta.get("target_agent_id") or "") == agent.id:
                agent_docs.append(row)
        elif scope == "org":
            allowed = meta.get("allowed_agents") or []
            if not allowed or agent.id in allowed:
                org_docs.append(row)
    lines, seen = [], set()
    for row in agent_docs + org_docs:
        meta = row.extra_data or {}
        digest = str(meta.get("content_hash") or hashlib.sha256(
            str(row.value or "").encode()).hexdigest())
        if digest in seen:
            continue
        seen.add(digest)
        title = str(meta.get("title") or row.key)
        version = str(meta.get("version") or "1")
        lines.append(f"- {title} v{version}: {str(row.value or '')[:500]}")
        if len(lines) >= max(1, limit):
            break
    return lines


async def render_instruction(db, task: SharedTask, agent: Agent) -> str:
    parts = [
        f"Task: {task.title}",
        f"Objective: {task.objective or task.title}",
        f"Expected deliverable: {task.expected_deliverable or 'a short written result'}",
        "Work only inside your role. If this needs a decision or capacity outside "
        "your scope, call notify_human with the context and options instead of "
        "guessing or committing anything.",
    ]
    context = await load_org_context(db, task, agent)
    if context:
        parts.append("Company context:\n" + "\n".join(context))
    if task.inputs:
        parts.append("Context: " + str(task.inputs)[:2000])
    return "\n\n".join(parts)


async def _conversation(db, task: SharedTask, agent: Agent) -> Conversation | None:
    conv = (await db.execute(
        select(Conversation).where(
            Conversation.org_id == task.org_id,
            Conversation.channel == "ocp",
            Conversation.external_id == f"task:{task.id}",
        ).order_by(Conversation.created_at.desc())
    )).scalars().first()
    if conv:
        return conv
    from aios.core.limits import check_org_limits

    allowed, reason = await check_org_limits(task.org_id, db)
    if not allowed:
        logger.warning(
            "shared_task: task %s conversation not created (org limit): %s", task.id, reason
        )
        return None
    conv = Conversation(
        org_id=task.org_id,
        channel="ocp",
        external_id=f"task:{task.id}",
        agent_id=agent.id,
        extra_data={"ocp_task_id": task.id},
    )
    db.add(conv)
    await db.flush()
    return conv


async def _run_agent(
    db, agent: Agent, conv_id: str, instruction: str, attribution: dict | None = None
) -> str:
    gov = agent.governance_config or {}
    if gov.get("autonomous", True) or gov.get("autonomy") == "autonomous":
        from aios.core.autonomous_agent import AutonomousAgent

        return await AutonomousAgent(agent, attribution=attribution).run(
            conv_id, instruction, db
        )
    from aios.core.agent import AgentRuntime

    return await AgentRuntime(
        agent, actor_user_id="", attribution=attribution
    ).run(conv_id, instruction, db)


async def _notify_owner(task: SharedTask, text: str, urgency: str) -> None:
    try:
        from aios.core.owner_notify import deliver_owner

        await deliver_owner(task.org_id, f"[OCP task {task.id}] {text}", urgency=urgency, requires_ack=True)
    except Exception:
        logger.exception("shared_task: owner notification failed for task %s", task.id)


def _record(db, task: SharedTask, event_type: str, actor_id: str, payload: dict) -> None:
    record_org_event(
        db,
        org_id=task.org_id,
        event_type=event_type,
        actor_type="agent",
        actor_id=actor_id,
        entity_type="shared_task",
        entity_id=task.id,
        payload=payload,
    )


async def run_shared_task(db, task_id: str) -> dict:
    """Claim and run one ready task. Caller owns the final commit/rollback.

    Returns a small status dict; never raises for business outcomes (missing
    agent, missing grant, HITL, agent failure) — those become `blocked` tasks
    with an owner notification, not worker crashes.
    """
    task = await db.get(SharedTask, task_id)
    if not task:
        return {"skipped": "task_not_found"}
    if task.status != "ready":
        return {"skipped": f"status:{task.status}"}

    agent = await resolve_agent(db, task)
    if agent is None:
        await _notify_owner(task, f"No active agent for '{task.title}'. Needs your assignment.", "blocker")
        return {"blocked": "no_agent", "task_id": task_id}

    allowed, reason = await may_work(db, task, agent)
    if not allowed:
        await _notify_owner(task, f"'{task.title}' lacks authority ({reason}).", "blocker")
        return {"blocked": "no_grant", "task_id": task_id}

    # Atomic claim. Two dispatches of one task must not both run the agent.
    history = list(task.audit_history or [])
    history.append({
        "at": _now().isoformat(),
        "from": "ready",
        "to": "in_progress",
        "actor_type": "agent",
        "actor_id": agent.id,
        "reason": "dispatched by shared task work loop",
    })
    claimed = await db.execute(
        update(SharedTask)
        .where(SharedTask.id == task.id, SharedTask.status == "ready")
        .values(status="in_progress", audit_history=history, updated_at=_now())
    )
    if claimed.rowcount != 1:
        return {"skipped": "already_claimed", "task_id": task_id}
    await db.refresh(task)
    _record(db, task, "task.dispatched", agent.id, {"agent_id": agent.id})

    conv = await _conversation(db, task, agent)
    if conv is None:
        # Task already claimed to in_progress; dispatch skipped.
        logger.warning(
            "shared_task: task %s skipped (org limit) for agent %s", task.id, agent.id
        )
        return {"skipped": "org_limit", "task_id": task.id}
    instruction = await render_instruction(db, task, agent)
    db.add(Message(
        conversation_id=conv.id,
        org_id=task.org_id,
        role="user",
        content=instruction,
        extra_data={"ocp_task_id": task.id},
    ))
    await db.commit()

    try:
        output = await _run_agent(
            db,
            agent,
            conv.id,
            instruction,
            attribution={"mission_id": task.mission_id, "task_id": task.id},
        )
    except Exception as exc:
        logger.exception("shared task %s failed for agent %s", task.id, agent.id)
        db.add(Message(
            conversation_id=conv.id,
            org_id=task.org_id,
            role="assistant",
            content=f"Work failed: {str(exc)[:1000]}",
        ))
        transition_task(task, "blocked", "agent", agent.id, reason=f"run failed: {str(exc)[:400]}")
        task.inputs = {**(task.inputs or {}), "ocp_last_run": {"status": "failed", "error": str(exc)[:1000]}}
        _record(db, task, "task.blocked", agent.id, {"reason": "run_failed"})
        await db.commit()
        await _notify_owner(task, f"'{task.title}' failed: {str(exc)[:300]}", "blocker")
        return {"blocked": "run_failed", "task_id": task_id}

    hitl = HITL_MARKER in (output or "")
    status = "blocked" if hitl else "review"
    task.inputs = {
        **(task.inputs or {}),
        "ocp_last_run": {"status": status, "agent_id": agent.id, "output": str(output)[:4000]},
    }
    transition_task(
        task, status, "agent", agent.id,
        reason="approval required" if hitl else "deliverable ready for coordinator review",
    )
    db.add(Message(
        conversation_id=conv.id,
        org_id=task.org_id,
        role="assistant",
        content=str(output)[:8000],
    ))
    _record(db, task, "task.blocked" if hitl else "task.ready_for_review", agent.id, {"status": status})
    await db.commit()

    if hitl:
        await _notify_owner(task, f"'{task.title}' paused for your approval.", "blocker")
    return {"ok": True, "status": status, "task_id": task_id}
