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
    can_agent_work_task,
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


async def _goal_ancestry(db, task: SharedTask) -> list[str]:
    """Mission + goal chain above this task, root-ward. Org-checked.

    The task row already carries mission_id -> goal_id -> parent goal; the
    agent only sees them if deterministic code puts them in the instruction.
    Bounded depth, missing/cross-org links stop the walk silently.
    """
    mission_id = getattr(task, "mission_id", None)
    if not mission_id:
        return []
    try:
        from aios.governance.mission import Mission
        from aios.governance.ocp import OrgGoal

        mission = await db.get(Mission, mission_id)
        if not mission or str(mission.org_id) != str(task.org_id):
            return []
        lines = [f"Mission: {mission.title or mission.id}"]
        if mission.objective:
            lines.append(f"Mission objective: {mission.objective}")
        if mission.desired_outcome:
            lines.append(f"Desired outcome: {mission.desired_outcome}")
        seen: set[str] = set()
        goal_id = mission.goal_id
        while goal_id and goal_id not in seen and len(seen) < 10:
            seen.add(str(goal_id))
            goal = await db.get(OrgGoal, goal_id)
            if not goal or str(goal.org_id) != str(task.org_id):
                break
            metric = ""
            if goal.metric_name or goal.target is not None:
                metric = f" (metric {goal.metric_name or '?'}: {goal.current} -> {goal.target})"
            lines.append(f"Goal: {goal.title}{metric}")
            goal_id = goal.parent_id
        return lines
    except Exception:
        logger.debug("shared_task: goal ancestry unavailable for task %s", task.id, exc_info=True)
        return []


async def render_instruction(db, task: SharedTask, agent: Agent) -> str:
    parts = [
        f"Task: {task.title}",
        f"Objective: {task.objective or task.title}",
        f"Expected deliverable: {task.expected_deliverable or 'a short written result'}",
        "Work only inside your role. If this needs a decision or capacity outside "
        "your scope, call notify_human with the context and options instead of "
        "guessing or committing anything.",
        "Finish with durable progress in your reply: what you did, the evidence, "
        "and the next action. If blocked, name who or what unblocks you. "
        "A plan announced without action does not count as done.",
    ]
    ancestry = await _goal_ancestry(db, task)
    if ancestry:
        parts.append("Why this work exists:\n" + "\n".join(ancestry))
    context = await load_org_context(db, task, agent)
    if context:
        parts.append("Company context:\n" + "\n".join(context))
    if task.inputs:
        parts.append("Context: " + str(task.inputs)[:2000])
    return "\n\n".join(parts)


# --- Execution policy: runtime-enforced review/approval stages -----------

MAX_POLICY_CYCLES = 3


def normalize_execution_policy(policy) -> list[dict]:
    """Validate a task execution_policy into clean single-participant stages."""
    if not isinstance(policy, dict):
        return []
    stages: list[dict] = []
    for raw in policy.get("stages") or []:
        if not isinstance(raw, dict):
            continue
        stype = str(raw.get("type") or "review").strip().lower()
        if stype not in ("review", "approval"):
            continue
        agent_id = str(raw.get("agent_id") or "").strip() or None
        user_id = str(raw.get("user_id") or "").strip() or None
        if agent_id:
            user_id = None
        if not agent_id and not user_id:
            continue
        stage = {"type": stype, "agent_id": agent_id, "user_id": user_id}
        if stage not in stages:
            stages.append(stage)
    return stages


def parse_review_decision(output) -> str:
    """Last DECISION token wins; no token = not approved (fail closed)."""
    import re

    matches = re.findall(r"DECISION:\s*(approved|changes_requested)", str(output or ""), flags=re.I)
    if not matches:
        return "changes_requested"
    return matches[-1].lower()


def _policy_state(task: SharedTask) -> dict:
    st = getattr(task, "execution_state", None)
    return dict(st) if isinstance(st, dict) else {}


def _advance_stage(task: SharedTask, state: dict, stages: list[dict], actor_id: str, start_idx: int) -> tuple[str, str | None]:
    """Route from in_progress to the next stage. Returns (outcome, dispatch_role)."""
    decisions = list(state.get("decisions") or [])
    executor = state.get("executor_agent_id")
    idx = start_idx
    while idx < len(stages):
        stage = stages[idx]
        pid = stage.get("agent_id") or stage.get("user_id")
        if stage.get("agent_id") and pid == executor:
            decisions.append({
                "stage_index": idx, "stage_type": stage.get("type"), "actor_id": "system",
                "outcome": "skipped_self_review", "reason": "executor cannot review own work",
                "at": _now().isoformat(),
            })
            idx += 1
            continue
        state["decisions"] = decisions
        state["current_index"] = idx
        state["resume_executor"] = False
        if stage.get("agent_id"):
            state["status"] = "pending"
            state["current_participant_agent_id"] = pid
            task.owner_type = "agent"
            task.owner_id = pid
            transition_task(task, "review", "agent", actor_id, f"execution-policy {stage.get('type')} routed")
            task.execution_state = state
            return "awaiting_agent_review", "review"
        state["status"] = "awaiting_human"
        state.pop("current_participant_agent_id", None)
        task.owner_type = "human"
        task.owner_id = pid
        transition_task(task, "review", "agent", actor_id, f"execution-policy {stage.get('type')} routed to human")
        task.execution_state = state
        return "awaiting_human", None
    state["decisions"] = decisions
    state["current_index"] = idx
    state["status"] = "completed"
    state["resume_executor"] = False
    state.pop("current_participant_agent_id", None)
    task.owner_type = "human"
    task.owner_id = None
    transition_task(task, "review", "agent", actor_id, "execution-policy stages completed")
    task.execution_state = state
    return "completed", None


def _route_after_execute(task: SharedTask, state: dict, stages: list[dict], executor_id: str) -> tuple[str, str | None]:
    if not state or state.get("executor_agent_id") != executor_id:
        state = {
            "executor_agent_id": executor_id, "current_index": 0, "decisions": [],
            "cycles": 0, "status": "pending", "resume_executor": False,
        }
    else:
        state = dict(state)
        state["resume_executor"] = False
    return _advance_stage(task, state, stages, executor_id, int(state.get("current_index") or 0))


def _route_after_review(task: SharedTask, state: dict, stages: list[dict], actor_id: str, outcome: str, reason: str) -> tuple[str, str | None]:
    decisions = list(state.get("decisions") or [])
    idx = int(state.get("current_index") or 0)
    decisions.append({
        "stage_index": idx,
        "stage_type": stages[idx].get("type") if idx < len(stages) else None,
        "actor_id": actor_id, "outcome": outcome, "reason": str(reason)[:1000],
        "at": _now().isoformat(),
    })
    state["decisions"] = decisions
    if outcome != "approved":
        cycles = int(state.get("cycles") or 0) + 1
        state["cycles"] = cycles
        if cycles > MAX_POLICY_CYCLES:
            state["status"] = "exhausted"
            state["resume_executor"] = False
            task.owner_type = "human"
            task.owner_id = None
            transition_task(task, "review", "agent", actor_id, "execution-policy cycles exhausted")
            task.execution_state = state
            return "exhausted", None
        state["status"] = "changes_requested"
        state["resume_executor"] = True
        task.owner_type = "agent"
        task.owner_id = state.get("executor_agent_id")
        transition_task(task, "review", "agent", actor_id, "changes requested")
        task.execution_state = state
        return "changes_requested", "execute"
    return _advance_stage(task, state, stages, actor_id, idx + 1)


async def _dispatch_policy_role(task: SharedTask, role: str | None) -> None:
    if not role:
        return
    from aios.tasks.queue import enqueue_task

    job = await enqueue_task(
        "aios.tasks.jobs.run_shared_task_job",
        {"task_id": task.id, "org_id": task.org_id, "execution_role": role},
    )
    if job is None:
        logger.warning("shared_task: policy dispatch enqueue failed task=%s role=%s", task.id, role)


async def render_review_instruction(db, task: SharedTask, agent: Agent) -> str:
    last_run = (task.inputs or {}).get("ocp_last_run") or {}
    deliverable = str(last_run.get("output") or "(no deliverable recorded)")
    parts = [
        f"Review task: {task.title}",
        f"Objective: {task.objective or task.title}",
        f"Expected deliverable: {task.expected_deliverable or 'a short written result'}",
        "You are the reviewer, not the executor. Judge only whether the "
        "deliverable below meets the objective and expected deliverable. "
        "Do not redo the work yourself.",
        f"Deliverable to review:\n{deliverable[:6000]}",
        "End with exactly one decision line: 'DECISION: approved' if it "
        "meets the expected deliverable, otherwise "
        "'DECISION: changes_requested' followed by what must change.",
    ]
    ancestry = await _goal_ancestry(db, task)
    if ancestry:
        parts.append("Why this work exists:\n" + "\n".join(ancestry))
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
    from aios.core.external_agent import ExternalHttpAgent, is_external_agent

    if is_external_agent(agent):
        return await ExternalHttpAgent(agent, attribution=attribution).run(
            conv_id, instruction, db
        )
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


async def run_shared_task(db, task_id: str, role: str | None = None) -> dict:
    """Claim and run one ready task. Caller owns the final commit/rollback.

    Returns a small status dict; never raises for business outcomes (missing
    agent, missing grant, HITL, agent failure) — those become `blocked` tasks
    with an owner notification, not worker crashes.

    Modes: execute (ready, or review with resume_executor after a changes
    request) and review (execution-policy stage routed to this agent).
    """
    task = await db.get(SharedTask, task_id)
    if not task:
        return {"skipped": "task_not_found"}

    state = _policy_state(task)
    stages = normalize_execution_policy(getattr(task, "execution_policy", None))
    executor_id = str(state.get("executor_agent_id") or "")
    participant_id = str(state.get("current_participant_agent_id") or "")
    is_review = role == "review" or (
        state.get("status") == "pending"
        and bool(task.owner_id)
        and str(task.owner_id) == participant_id
        and bool(participant_id)
        and str(task.owner_id) != executor_id
    )
    is_resume = (
        not is_review
        and bool(state.get("resume_executor"))
        and bool(task.owner_id)
        and str(task.owner_id) == executor_id
    )
    mode = "review" if is_review else "execute"
    if is_review or is_resume:
        if task.status not in ("ready", "review"):
            return {"skipped": f"status:{task.status}"}
        claim_from = task.status
    else:
        if task.status != "ready":
            return {"skipped": f"status:{task.status}"}
        claim_from = "ready"

    agent = await resolve_agent(db, task)
    if agent is None:
        await _notify_owner(task, f"No active agent for '{task.title}'. Needs your assignment.", "blocker")
        return {"blocked": "no_agent", "task_id": task_id}

    if not can_agent_work_task(task, agent.id):
        await _notify_owner(task, f"'{task.title}' é privada e este agente não está na lista de acesso.", "blocker")
        return {"blocked": "private_agent", "task_id": task_id}

    allowed, reason = await may_work(db, task, agent)
    if not allowed:
        await _notify_owner(task, f"'{task.title}' lacks authority ({reason}).", "blocker")
        return {"blocked": "no_grant", "task_id": task_id}

    # Atomic claim. Two dispatches of one task must not both run the agent.
    history = list(task.audit_history or [])
    history.append({
        "at": _now().isoformat(),
        "from": claim_from,
        "to": "in_progress",
        "actor_type": "agent",
        "actor_id": agent.id,
        "reason": (
            "execution-policy review dispatched" if is_review
            else "execution-policy resume dispatched" if is_resume
            else "dispatched by shared task work loop"
        ),
    })
    claimed = await db.execute(
        update(SharedTask)
        .where(SharedTask.id == task.id, SharedTask.status == claim_from)
        .values(status="in_progress", audit_history=history, updated_at=_now())
    )
    if claimed.rowcount != 1:
        return {"skipped": "already_claimed", "task_id": task_id}
    await db.refresh(task)
    _record(db, task, "task.dispatched", agent.id, {"agent_id": agent.id, "role": mode})

    conv = await _conversation(db, task, agent)
    if conv is None:
        # Task already claimed to in_progress; dispatch skipped.
        logger.warning(
            "shared_task: task %s skipped (org limit) for agent %s", task.id, agent.id
        )
        return {"skipped": "org_limit", "task_id": task.id}
    if is_review:
        instruction = await render_review_instruction(db, task, agent)
    else:
        instruction = await render_instruction(db, task, agent)
        if is_resume:
            decisions = state.get("decisions") or []
            last_reason = str(decisions[-1].get("reason") or "") if decisions else ""
            if last_reason:
                instruction += f"\n\nChanges requested by the reviewer:\n{last_reason[:2000]}"
            state = dict(state)
            state["resume_executor"] = False
            task.execution_state = state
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
    if hitl:
        task.inputs = {
            **(task.inputs or {}),
            "ocp_last_run": {"status": "blocked", "agent_id": agent.id, "output": str(output)[:4000], "role": mode},
        }
        transition_task(task, "blocked", "agent", agent.id, reason="approval required")
        db.add(Message(
            conversation_id=conv.id,
            org_id=task.org_id,
            role="assistant",
            content=str(output)[:8000],
        ))
        _record(db, task, "task.blocked", agent.id, {"status": "blocked", "role": mode})
        await db.commit()
        await _notify_owner(task, f"'{task.title}' paused for your approval.", "blocker")
        return {"ok": True, "status": "blocked", "task_id": task_id}

    db.add(Message(
        conversation_id=conv.id,
        org_id=task.org_id,
        role="assistant",
        content=str(output)[:8000],
    ))

    if is_review:
        decision = parse_review_decision(output)
        task.inputs = {
            **(task.inputs or {}),
            "ocp_last_run": {
                "status": f"review_{decision}", "agent_id": agent.id,
                "output": str(output)[:4000], "role": "review",
            },
        }
        routed, dispatch_role = _route_after_review(
            task, state, stages, agent.id, decision, str(output)[:1000]
        )
        _record(db, task, "task.review_decision", agent.id, {"decision": decision, "route": routed})
        await db.commit()
        await _dispatch_policy_role(task, dispatch_role)
        if routed == "exhausted":
            await _notify_owner(
                task,
                f"'{task.title}' review loop exhausted after {MAX_POLICY_CYCLES} cycles — needs your decision.",
                "blocker",
            )
        return {
            "ok": True, "status": task.status, "task_id": task_id,
            "mode": "review", "decision": decision, "execution_policy": routed,
        }

    if stages:
        task.inputs = {
            **(task.inputs or {}),
            "ocp_last_run": {
                "status": "review", "agent_id": agent.id,
                "output": str(output)[:4000], "role": "execute",
            },
        }
        routed, dispatch_role = _route_after_execute(task, state, stages, agent.id)
        _record(db, task, "task.policy_routed", agent.id, {"route": routed})
        await db.commit()
        await _dispatch_policy_role(task, dispatch_role)
        return {
            "ok": True, "status": task.status, "task_id": task_id,
            "mode": "execute", "execution_policy": routed,
        }

    task.inputs = {
        **(task.inputs or {}),
        "ocp_last_run": {"status": "review", "agent_id": agent.id, "output": str(output)[:4000]},
    }
    transition_task(
        task, "review", "agent", agent.id,
        reason="deliverable ready for coordinator review",
    )
    _record(db, task, "task.ready_for_review", agent.id, {"status": "review"})
    await db.commit()
    return {"ok": True, "status": "review", "task_id": task_id}
