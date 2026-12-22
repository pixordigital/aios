"""Founder-coordinated business runs.

An approved plan becomes real SharedTasks and controlled business effects. No
step runs before a human decision is approved; no effect bypasses the controlled
registry. Durability lives in the parent task inputs, not in memory.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections import deque
from contextlib import nullcontext
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from aios.core.business_execution_service import (
    ExecutionDenied,
    execute_controlled_business_action,
)
from aios.core.kpi_instrumentation import record_mission_outcome
from aios.core.mission_verifier import verify_business_run_outcome
from aios.db.models import Agent, Organization
from aios.governance.ocp import (
    DECISION_PROTOCOL_FIELDS,
    TASK_TRANSITIONS,
    DecisionRecord,
    Department,
    OrgGoal,
    SharedTask,
    TransitionError,
    decision_level,
    record_org_event,
    transition_task,
)
from aios.governance.mission import (
    MISSION_TERMINAL_STATES,
    Mission,
    MissionSpec,
    MissionTask,
    MissionTaskSpec,
    create_mission,
    mission_event,
    awalk_mission_to,
)

logger = logging.getLogger(__name__)

CHANGE_TYPE = "execute_approved_process"
_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


class BusinessStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["agent", "business"]
    name: str = Field(min_length=1, max_length=120)

    # agent step: agent.name slug, Department.slug
    agent: str | None = None
    department: str | None = None
    instruction: str = ""
    expected_deliverable: str = ""

    # business step: controlled registry adapter/action
    adapter: str | None = None
    action: str | None = None
    payload: dict = Field(default_factory=dict)


class BusinessRunSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_slug: str
    title: str
    goal_id: str | None = None
    version: str = "1"
    steps: list[BusinessStep] = Field(min_length=1, max_length=20)
    # Run-level KPI/outcome criteria checked against actual receipts +
    # agent deliverables before completion. Empty = per-step checks only.
    success_criteria: list[str] = Field(default_factory=list, max_length=50)
    # When True AND the org has auto_approve_business_runs enabled, the run is
    # approved automatically instead of awaiting a human decision.
    auto_approve: bool = False


def plan_hash(spec: BusinessRunSpec) -> str:
    """Canonical hash of the approved plan. Same plan always hashes the same."""
    data = spec.model_dump(mode="json")
    if not data.get("success_criteria"):  # keep legacy hashes byte-identical
        data.pop("success_criteria", None)
    canonical = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _fail(reason: str) -> dict[str, Any]:
    return {"ok": False, "status": "blocked", "reason": reason}


def _read_ctx(db):
    """Reads must not autoflush pending steps before a side effect claim.

    A flush inside a SQLite request would hold the write lock while the
    idempotency store (separate connection) tries to claim the same file.
    """
    session = getattr(db, "_session", None)
    if session is None and hasattr(db, "no_autoflush"):
        return db.no_autoflush
    return session.no_autoflush if session is not None else nullcontext()


def _brief(value: Any, limit: int = 300) -> str:
    return str(value or "")[:limit]


def _transition_to(
    task: SharedTask,
    target: str,
    *,
    actor_type: str,
    actor_id: str,
    reason: str,
) -> None:
    """Walk the legal OCP transition graph; never force an illegal state."""
    if task.status == target:
        return
    queue: deque[list[str]] = deque([[task.status]])
    seen = {task.status}
    path: list[str] | None = None
    while queue and path is None:
        current = queue.popleft()
        for nxt in TASK_TRANSITIONS.get(current[-1], ()):
            if nxt == target:
                path = current + [nxt]
                break
            if nxt not in seen:
                seen.add(nxt)
                queue.append(current + [nxt])
    if path is None:
        raise TransitionError(f"illegal transition {task.status} -> {target}")
    for nxt in path[1:]:
        transition_task(task, nxt, actor_type, actor_id, reason)


def _justification(
    spec: BusinessRunSpec,
    *,
    plan_hash_value: str,
    objective: str,
    run_task_id: str,
) -> dict[str, Any]:
    """Minimal, source-derived protocol entries. No invented metrics."""
    agent_steps = [s.name for s in spec.steps if s.kind == "agent"]
    business_steps = [f"{s.adapter}.{s.action}" for s in spec.steps if s.kind == "business"]
    fields: dict[str, Any] = {
        "proposal": f"Execute approved business run {spec.title!r} (v{spec.version}, {len(spec.steps)} steps).",
        "necessity": f"Advance the approved plan {plan_hash_value[:8]} with recorded step state.",
        "business_value": objective or spec.title,
        "lawful_compliance": [
            "Business effects only through the controlled registry",
            "Idempotency key required per side effect",
        ],
        "process_improvement": f"Step states and receipts recorded on run task {run_task_id}.",
        "expected_gains": agent_steps + business_steps,
        "costs": ["Costs not stated in the plan; only already provisioned agents are used"],
        "risks": ["Side effect denial blocks the run and notifies the owner"],
        "alternatives": ["Keep the plan unexecuted until a human starts each step"],
        "implementation": [f"{i + 1}. {s.name} ({s.kind})" for i, s in enumerate(spec.steps)],
        "success_criteria": [s.expected_deliverable for s in spec.steps if s.expected_deliverable]
        or [f"controlled execution of {len(business_steps)} side effect(s)"],
        "recommendation": f"Proceed only after approval of plan {plan_hash_value[:8]}.",
    }
    # Trust the code's field tuple as the source of truth; do not invent extras.
    return {field: fields[field] for field in DECISION_PROTOCOL_FIELDS}


def _mission_spec_from_business(spec: BusinessRunSpec, *, objective: str) -> MissionSpec:
    """Business runs are a compatibility projection of a mission plan."""
    tasks: list[MissionTaskSpec] = []
    previous: str | None = None
    for index, step in enumerate(spec.steps):
        key = f"step-{index}"
        tasks.append(
            MissionTaskSpec(
                key=key,
                kind=step.kind,
                name=step.name,
                agent=step.agent,
                department=step.department,
                instruction=step.instruction,
                expected_deliverable=step.expected_deliverable,
                adapter=step.adapter,
                action=step.action,
                payload=dict(step.payload or {}),
                depends_on=[previous] if previous else [],
            )
        )
        previous = key
    return MissionSpec(
        org_slug=spec.org_slug,
        title=spec.title,
        objective=objective or spec.title or "business run",
        desired_outcome=spec.title,
        success_criteria=(
            [s.expected_deliverable for s in spec.steps if s.expected_deliverable]
            + list(getattr(spec, "success_criteria", None) or [])
        )
        or [f"controlled execution of {len(spec.steps)} step(s)"],
        priority=3,
        origin="business_run",
        trigger={"goal_id": spec.goal_id},
        owner_type="human",
        risk_class="low",
        goal_id=spec.goal_id,
        tasks=tasks,
    )


async def _ensure_mission(
    db, task: SharedTask, spec: BusinessRunSpec, run: dict, actor_id: str
) -> Mission | None:
    """Return the mission for a run, creating it for legacy JSON-only rows."""
    with _read_ctx(db):
        mission = await db.get(Mission, str(task.mission_id)) if task.mission_id else None
    if mission is not None:
        return mission
    mission = await create_mission(
        db,
        _mission_spec_from_business(spec, objective=task.objective or spec.title),
        actor_id,
        org_id=task.org_id,
        actor_type="human",
    )
    await awalk_mission_to(
        mission, "awaiting_approval", actor_type="human", actor_id=actor_id,
        reason="legacy business run adopted", db=db,
    )
    task.mission_id = mission.id
    return mission


async def _mission_task_row(db, mission_id: str, key: str) -> MissionTask | None:
    with _read_ctx(db):
        return (
            await db.execute(
                select(MissionTask).where(
                    MissionTask.mission_id == mission_id, MissionTask.task_key == key
                )
            )
        ).scalars().first()


async def _resolve_plan(db, spec: BusinessRunSpec) -> tuple[Organization, OrgGoal | None, dict[int, Agent], dict[int, Department]]:
    org = (
        await db.execute(select(Organization).where(Organization.slug == spec.org_slug))
    ).scalars().first()
    if org is None:
        raise ValueError(f"unknown organization slug: {spec.org_slug!r}")

    goal: OrgGoal | None = None
    if spec.goal_id:
        goal = await db.get(OrgGoal, spec.goal_id)
        if goal is None or goal.org_id != org.id:
            raise ValueError("goal does not belong to the organization")

    agents: dict[int, Agent] = {}
    departments: dict[int, Department] = {}
    for index, step in enumerate(spec.steps):
        if step.kind == "agent":
            if not (step.agent or "").strip():
                raise ValueError(f"step {index}: agent slug required")
            agent = (
                await db.execute(
                    select(Agent).where(Agent.org_id == org.id, Agent.name == step.agent)
                )
            ).scalars().first()
            if agent is None:
                raise ValueError(f"step {index}: unknown agent {step.agent!r}")
            agents[index] = agent
        if step.department:
            dept = (
                await db.execute(
                    select(Department).where(
                        Department.org_id == org.id, Department.slug == step.department
                    )
                )
            ).scalars().first()
            if dept is None:
                raise ValueError(f"step {index}: unknown department {step.department!r}")
            departments[index] = dept
        if step.kind == "business" and (not (step.adapter or "").strip() or not (step.action or "").strip()):
            raise ValueError(f"step {index}: adapter and action required")
    return org, goal, agents, departments


async def create_business_run(db, spec: BusinessRunSpec, actor_id: str) -> dict[str, Any]:
    """Create the run task and its proposed decision. Caller commits."""
    org, goal, _agents, _departments = await _resolve_plan(db, spec)
    from aios.core.limits import check_org_limits
    allowed, reason = await check_org_limits(org.id, db)
    if not allowed:
        raise ValueError(reason)
    digest = plan_hash(spec)
    objective = goal.description if goal and goal.description else spec.title

    mission = await create_mission(
        db,
        _mission_spec_from_business(spec, objective=objective),
        actor_id,
        org_id=org.id,
        actor_type="human",
    )
    _auto = bool(getattr(spec, "auto_approve", False)) and bool(
        (org.extra_data or {}).get("auto_approve_business_runs")
    )
    if _auto:
        await awalk_mission_to(
            mission, "approved", actor_type="system", actor_id=actor_id or "system",
            reason="org policy auto-approves recurring business run", db=db,
        )
    else:
        await awalk_mission_to(
            mission, "awaiting_approval", actor_type="human", actor_id=actor_id,
            reason="business run awaits founder approval", db=db,
        )

    parent = SharedTask(
        org_id=org.id,
        mission_id=mission.id,
        title=spec.title,
        objective=objective,
        status="new",
        owner_type="human",
        owner_id=actor_id,
        inputs={
            "business_run": {
                "spec": spec.model_dump(mode="json"),
                "plan_hash": digest,
                "step_states": [],
                "receipts": [],
                "decision_id": None,
                "mission_id": mission.id,
            }
        },
    )
    db.add(parent)
    await db.flush()

    decision = DecisionRecord(
        org_id=org.id,
        level=decision_level(CHANGE_TYPE),
        change_type=CHANGE_TYPE,
        title=spec.title,
        requested_by_type="human",
        requested_by_id=actor_id,
        linked_task_ids=[parent.id],
        justification=_justification(
            spec,
            plan_hash_value=digest,
            objective=objective,
            run_task_id=parent.id,
        ),
        evidence={"plan_hash": digest, "goal_id": spec.goal_id, "run_task_id": parent.id},
    )
    if _auto:
        from datetime import datetime, timezone
        decision.status = "approved"
        decision.decided_by = actor_id or "system"
        decision.decided_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(decision)
    await db.flush()

    # Replace the JSON value so SQLAlchemy detects the change after flush.
    parent.inputs = {
        **parent.inputs,
        "business_run": {**parent.inputs["business_run"], "decision_id": decision.id},
    }
    record_org_event(
        db,
        org_id=org.id,
        event_type="run.created",
        actor_type="human",
        actor_id=actor_id,
        entity_type="shared_task",
        entity_id=parent.id,
        payload={"plan_hash": digest, "steps": len(spec.steps), "decision_id": decision.id},
    )
    record_org_event(
        db,
        org_id=org.id,
        event_type="decision.proposed",
        actor_type="human",
        actor_id=actor_id,
        entity_type="decision_record",
        entity_id=decision.id,
        payload={"plan_hash": digest, "level": decision.level, "run_task_id": parent.id},
    )
    return {"run_task_id": parent.id, "decision_id": decision.id, "plan_hash": digest}


def _deliverable(raw: Any) -> str:
    """Accept ocp_last_run as a string or a dict without ever raising."""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        for key in ("deliverable", "output", "result", "text", "content"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                return value
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False)
    return ""


def _interpolate(value: Any, context: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _PLACEHOLDER.sub(lambda m: context.get(m.group(1).strip(), ""), value)
    if isinstance(value, dict):
        return {k: _interpolate(v, context) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v, context) for v in value]
    return value


def _declared_criteria(spec: BusinessRunSpec) -> list[str]:
    """Run-level KPI/outcome criteria actually declared on the run."""
    return [
        str(c or "").strip()
        for c in (getattr(spec, "success_criteria", None) or [])
        if str(c or "").strip()
    ]


async def _agent_evidence(
    db, task: SharedTask, spec: BusinessRunSpec, states: list[dict]
) -> list[str]:
    """Agent-step deliverables gathered from dispatched child tasks."""
    ctx = await _run_context(db, task, spec, states)
    lines: list[str] = []
    for i, st in enumerate(spec.steps):
        if st.kind != "agent":
            continue
        deliverable = ctx.get(f"steps.{i}.deliverable") or ""
        if deliverable:
            lines.append(f"step {i} {st.name}: {deliverable}")
    return lines


async def _run_context(db, task: SharedTask, spec: BusinessRunSpec, states: list[dict]) -> dict[str, str]:
    context: dict[str, str] = {}
    with _read_ctx(db):
        if spec.goal_id:
            goal = await db.get(OrgGoal, spec.goal_id)
            if goal is not None and goal.org_id == task.org_id:
                context["goal.title"] = str(goal.title or "")
                context["goal.description"] = str(goal.description or "")
        for state in states:
            if not isinstance(state, dict):
                continue
            try:
                index = int(state.get("index"))
            except (TypeError, ValueError):
                continue
            task_id = state.get("task_id")
            if not task_id:
                continue
            child = await db.get(SharedTask, str(task_id))
            if child is None or child.org_id != task.org_id:
                continue
            last_run = (child.inputs or {}).get("ocp_last_run")
            context[f"steps.{index}.deliverable"] = _deliverable(last_run)
    return context


def _safe_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    """Explicit allowlist: payloads and secrets never enter a receipt."""
    return {
        "index": receipt.get("index"),
        "adapter": _brief(receipt.get("adapter"), 120),
        "action": _brief(receipt.get("action"), 120),
        "idempotency_key": _brief(receipt.get("idempotency_key"), 160),
        "status": _brief(receipt.get("status"), 60),
        "detail": _brief(receipt.get("detail"), 300),
        "ok": bool(receipt.get("ok")),
    }


async def _load_run(db, run_task_id: str) -> tuple[SharedTask | None, BusinessRunSpec | None, dict, DecisionRecord | None]:
    with _read_ctx(db):
        task = await db.get(SharedTask, run_task_id)
        if task is None:
            return None, None, {}, None
        run = (task.inputs or {}).get("business_run")
        if not isinstance(run, dict) or not run.get("plan_hash") or not run.get("spec"):
            return task, None, run if isinstance(run, dict) else {}, None
        decision = None
        decision_id = run.get("decision_id")
        if decision_id:
            decision = await db.get(DecisionRecord, str(decision_id))
    try:
        spec = BusinessRunSpec.model_validate(run["spec"])
    except Exception:
        spec = None
    return task, spec, run, decision


async def advance_business_run(db, run_task_id: str, actor_id: str) -> dict[str, Any]:
    """Advance exactly one step. Fail closed before any write."""
    task, spec, run, decision = await _load_run(db, run_task_id)
    if task is None or spec is None:
        return _fail("invalid business run task")
    digest = str(run.get("plan_hash") or "")
    if plan_hash(spec) != digest:
        return _fail("plan hash mismatch")
    if decision is None or decision.org_id != task.org_id:
        return _fail("decision missing or organization mismatch")
    if str(decision.id) != str(run.get("decision_id")):
        return _fail("decision id mismatch")
    if str(decision.change_type) != CHANGE_TYPE:
        return _fail("decision change type mismatch")
    if decision.status != "approved" or not str(decision.decided_by or "").strip():
        return _fail("business run not approved by a human")
    evidence = decision.evidence or {}
    if evidence.get("plan_hash") != digest:
        return _fail("approved plan hash mismatch")
    if str(evidence.get("run_task_id")) != str(task.id):
        return _fail("approved run task mismatch")

    mission = await _ensure_mission(db, task, spec, run, actor_id)
    if mission is None:
        return _fail("mission missing for business run")

    states = [s for s in (run.get("step_states") or []) if isinstance(s, dict)]
    receipts = [r for r in (run.get("receipts") or []) if isinstance(r, dict)]
    done = {
        int(s["index"])
        for s in states
        if str(s.get("status")) in {"dispatched", "done", "completed"}
        and str(s.get("index", "")).isdigit()
    }

    def _persist(*, new_states: list[dict], new_receipts: list[dict]) -> None:
        task.inputs = {
            **task.inputs,
            "business_run": {
                **run,
                "mission_id": mission.id,
                "spec": spec.model_dump(mode="json"),
                "step_states": new_states,
                "receipts": [_safe_receipt(r) for r in new_receipts],
            },
        }

    next_index = next((i for i in range(len(spec.steps)) if i not in done), None)
    if next_index is None:
        # Real-world check: a completed run needs an ok receipt for every
        # business step (side effect actually executed via its adapter).
        missing = [
            i for i in range(len(spec.steps))
            if str(getattr(spec.steps[i], "kind", "") or "") == "business"
            and not any(
                isinstance(r, dict) and str(r.get("index")) == str(i) and bool(r.get("ok"))
                for r in receipts
            )
        ]
        if missing:
            return _fail(f"business run completed without ok receipts for steps {missing}")
        verdict = await verify_business_run_outcome(
            mission, task, receipts, criteria=_declared_criteria(spec),
            extra_evidence=await _agent_evidence(db, task, spec, states),
        )
        if not verdict.ok:
            reason = f"outcome verification failed: {verdict.reason}"
            if str(task.status or "") == "in_progress":
                _transition_to(
                    task, "blocked", actor_type="human", actor_id=actor_id, reason=reason,
                )
                await awalk_mission_to(
                    mission, "blocked", actor_type="human", actor_id=actor_id,
                    reason=reason, db=db,
                )
            return _fail(reason)
        _transition_to(
            task, "review", actor_type="human", actor_id=actor_id,
            reason="business run completed",
        )
        await awalk_mission_to(
            mission, "completed", actor_type="human", actor_id=actor_id,
            reason="business run completed", db=db,
        )
        # Batch 9: mission terminal outcome from real approved-run execution.
        # This block runs only when no further step exists, i.e. all steps done.
        record_mission_outcome(
            mission_id=mission.id,
            org_id=mission.org_id,
            outcome="completed",
            success=1.0,
        )
        mission.outcome_evidence = [
            *(mission.outcome_evidence or []),
            {"kind": "business_run", "plan_hash": digest, "steps": len(spec.steps)},
        ]
        record_org_event(
            db, org_id=task.org_id, event_type="business_run.completed",
            actor_type="human", actor_id=actor_id, entity_type="shared_task",
            entity_id=task.id, payload={"plan_hash": digest, "steps": len(spec.steps)},
        )
        return {"ok": True, "status": "completed"}

    context = await _run_context(db, task, spec, states)
    step = spec.steps[next_index]

    if step.kind == "agent":
        try:
            await awalk_mission_to(
                mission, "executing", actor_type="human", actor_id=actor_id,
                reason="approved business run executing", db=db,
            )
        except ValueError as exc:
            return _fail(f"mission cannot execute: {exc}")
        with _read_ctx(db):
            agent = (
                await db.execute(
                    select(Agent).where(Agent.org_id == task.org_id, Agent.name == step.agent)
                )
            ).scalars().first()
            dept = None
            if step.department:
                dept = (
                    await db.execute(
                        select(Department).where(
                            Department.org_id == task.org_id, Department.slug == step.department
                        )
                    )
                ).scalars().first()
        if agent is None:
            return _fail(f"step {next_index}: agent no longer available")
        if step.department and dept is None:
            return _fail(f"step {next_index}: department no longer available")
        child = SharedTask(
            id=str(uuid.uuid4()),
            org_id=task.org_id,
            mission_id=mission.id,
            title=f"{spec.title} / {step.name}",
            objective=_interpolate(step.instruction, context),
            status="triage",
            responsible_department_id=dept.id if dept else None,
            owner_type="agent",
            owner_id=agent.id,
            expected_deliverable=_interpolate(step.expected_deliverable, context),
            inputs={"business_run_id": str(task.id), "step_index": next_index},
        )
        db.add(child)
        transition_task(child, "ready", "human", actor_id, "business run step")
        mission_task = await _mission_task_row(db, mission.id, f"step-{next_index}")
        if mission_task is not None:
            mission_task.shared_task_id = child.id
            mission_task.status = "dispatched"
            mission_task.attempt = int(mission_task.attempt or 0) + 1
            db.add(mission_event(
                mission, event_type="mission.task_dispatched",
                actor_type="human", actor_id=actor_id,
                payload={"task_key": mission_task.task_key, "shared_task_id": child.id},
            ))
        record_org_event(
            db, org_id=task.org_id, event_type="business_run.step_dispatched",
            actor_type="human", actor_id=actor_id, entity_type="shared_task",
            entity_id=child.id,
            payload={"run_task_id": str(task.id), "step": next_index, "kind": "agent"},
        )
        # Imported here so the dispatch seam stays monkeypatchable.
        from aios.api.ocp import _dispatch_task_if_agent

        await _dispatch_task_if_agent(child, task.org_id)
        _persist(
            new_states=states + [
                {
                    "index": next_index,
                    "kind": "agent",
                    "task_id": child.id,
                    "status": "dispatched",
                }
            ],
            new_receipts=receipts,
        )
        _transition_to(
            task, "in_progress", actor_type="human", actor_id=actor_id,
            reason="business run step dispatched",
        )
        await awalk_mission_to(
            mission, "waiting", actor_type="human", actor_id=actor_id,
            reason="waiting for dispatched agent task", db=db,
        )
        return {
            "ok": True,
            "step": next_index,
            "status": "dispatched",
            "task_id": child.id,
        }

    key = f"business-run:{task.id}:{next_index}:{digest[:8]}"
    payload = _interpolate(dict(step.payload or {}), context)
    payload["org_id"] = task.org_id  # org scope cannot come from the plan
    receipt = {
        "index": next_index,
        "adapter": step.adapter,
        "action": step.action,
        "idempotency_key": key,
        "status": "",
        "detail": "",
        "ok": False,
    }
    mission_task = await _mission_task_row(db, mission.id, f"step-{next_index}")

    async def _block(reason: str) -> dict[str, Any]:
        blocked_reason = f"business step {next_index} blocked: {reason}"
        _transition_to(
            task, "blocked", actor_type="human", actor_id=actor_id, reason=blocked_reason
        )
        if mission_task is not None:
            mission_task.status = "blocked"
            mission_task.outcome_evidence = {"blocked_reason": _brief(reason, 300)}
            db.add(mission_event(
                mission, event_type="mission.task_blocked",
                actor_type="human", actor_id=actor_id,
                payload={"task_key": mission_task.task_key, "reason": _brief(reason, 300)},
            ))
        await awalk_mission_to(
            mission, "blocked", actor_type="human", actor_id=actor_id,
            reason=blocked_reason, db=db,
        )
        record_org_event(
            db, org_id=task.org_id, event_type="business_run.blocked",
            actor_type="human", actor_id=actor_id, entity_type="shared_task",
            entity_id=task.id,
            payload={"run_task_id": str(task.id), "step": next_index, "reason": _brief(reason, 200)},
        )
        _persist(
            new_states=states + [
                {"index": next_index, "kind": "business", "status": "blocked"}
            ],
            new_receipts=receipts + [{**receipt, "status": "denied", "detail": _brief(reason, 300)}],
        )
        try:
            from aios.core.owner_notify import deliver_owner

            await deliver_owner(
                task.org_id,
                f"Business run {task.id} blocked at step {next_index}: {_brief(reason, 200)}",
                urgency="blocker",
                requires_ack=True,
            )
        except Exception:
            pass
        return {"ok": False, "status": "blocked", "step": next_index, "reason": blocked_reason}

    try:
        from aios.core.action_policy import load_org_deny_tools
        from aios.core.mission_verifier import review_sensitive_action

        org = await db.get(Organization, task.org_id)
        extra = getattr(org, "extra_data", None) or {}
        if bool(extra.get("auto_review_sensitive_actions")):
            deny_tools = await load_org_deny_tools(task.org_id)
            verdict = await review_sensitive_action(
                org_id=task.org_id,
                adapter=step.adapter or "",
                action=step.action or "",
                payload=payload,
                instructions=step.instruction or "",
                criteria=_declared_criteria(spec),
                deny_tools=deny_tools,
            )
            if not verdict.ok:
                raise ExecutionDenied(f"auto-review blocked: {verdict.reason}")
        result = await execute_controlled_business_action(
            adapter=step.adapter or "",
            action=step.action or "",
            payload=payload,
            idempotency_key=key,
            db=db,
            settings=None,
        )
        if not bool(getattr(result, "ok", False)):
            raise ExecutionDenied(f"side effect not executed ({getattr(result, 'status', 'unknown')})")
    except Exception as exc:
        reason = f"{type(exc).__name__}: {_brief(exc, 300)}"
        return await _block(reason)

    receipt.update(
        {
            "status": str(getattr(result, "status", "") or ""),
            "detail": str(getattr(result, "detail", "") or ""),
            "ok": True,
        }
    )
    # The durable idempotency store writes on its own connection, so the
    # mission transition must wait until the side effect is claimed.
    await awalk_mission_to(
        mission, "executing", actor_type="human", actor_id=actor_id,
        reason="approved business run executing", db=db,
    )
    new_states = states + [
        {"index": next_index, "kind": "business", "status": "done"}
    ]
    all_done = {
        int(s["index"])
        for s in new_states
        if str(s.get("index", "")).isdigit()
    } >= set(range(len(spec.steps)))
    if all_done:
        verdict = await verify_business_run_outcome(
            mission, task, receipts + [receipt],
            criteria=_declared_criteria(spec),
            extra_evidence=await _agent_evidence(db, task, spec, new_states),
        )
        if not verdict.ok:
            reason = f"outcome verification failed: {verdict.reason}"
            _transition_to(
                task, "blocked", actor_type="human", actor_id=actor_id, reason=reason,
            )
            if mission_task is not None:
                mission_task.status = "blocked"
                mission_task.outcome_evidence = _safe_receipt(receipt)
                db.add(mission_event(
                    mission, event_type="mission.task_blocked",
                    actor_type="human", actor_id=actor_id,
                    payload={"task_key": mission_task.task_key, "reason": _brief(reason, 300)},
                ))
            await awalk_mission_to(
                mission, "blocked", actor_type="human", actor_id=actor_id,
                reason=reason, db=db,
            )
            _persist(new_states=new_states, new_receipts=receipts + [receipt])
            return _fail(reason)
    if mission_task is not None:
        mission_task.status = "done"
        mission_task.outcome_evidence = _safe_receipt(receipt)
        db.add(mission_event(
            mission, event_type="mission.task_completed",
            actor_type="human", actor_id=actor_id,
            payload={"task_key": mission_task.task_key, "status": receipt["status"]},
        ))
    if all_done:
        _transition_to(
            task, "review", actor_type="human", actor_id=actor_id,
            reason="business run completed",
        )
        await awalk_mission_to(
            mission, "completed", actor_type="human", actor_id=actor_id,
            reason="business run completed", db=db,
        )
        record_org_event(
            db, org_id=task.org_id, event_type="business_run.completed",
            actor_type="human", actor_id=actor_id, entity_type="shared_task",
            entity_id=task.id, payload={"plan_hash": digest, "steps": len(spec.steps)},
        )
    else:
        record_org_event(
            db, org_id=task.org_id, event_type="business_run.step_executed",
            actor_type="human", actor_id=actor_id, entity_type="shared_task",
            entity_id=task.id,
            payload={"run_task_id": str(task.id), "step": next_index, "adapter": step.adapter},
        )
    _persist(new_states=new_states, new_receipts=receipts + [receipt])
    return {
        "ok": True,
        "step": next_index,
        "status": "completed" if all_done else "done",
        "receipt": _safe_receipt(receipt),
    }


async def run_business_run(db, run_task_id: str, actor_id: str) -> dict[str, Any]:
    """Coordinator-triggered loop over steps; approval and HITL stay intact."""
    cap = 2
    with _read_ctx(db):
        task = await db.get(SharedTask, run_task_id)
    if task is not None:
        raw = (task.inputs or {}).get("business_run")
        if isinstance(raw, dict) and raw.get("spec"):
            try:
                cap = len(BusinessRunSpec.model_validate(raw["spec"]).steps) + 2
            except Exception:
                pass
    last: dict[str, Any] = _fail("business run did not start")
    steps_run = 0
    for _ in range(cap):
        last = await advance_business_run(db, run_task_id, actor_id)
        if last.get("ok") is False or last.get("status") in {"waiting", "blocked", "completed"}:
            break
        steps_run += 1
    return {**last, "steps_run": steps_run}


# Auto-advance: an approved plan keeps executing without another human click.
# The founder's DecisionRecord is the approval; continuing it is execution.
_STEP_ACTIVE = {"new", "triage", "ready", "in_progress"}
_STEP_FAILED = {"blocked", "cancelled"}
_STEP_DELIVERED = {"review", "completed"}
_AUTO_ACTOR = "business_run_auto"


async def _block_run(db, task: SharedTask, step: Any, child_status: str) -> None:
    """Stop an approved run on a failed step and report once (parent leaves the scan set)."""
    reason = f"business run step {step} child task {child_status}"
    _transition_to(
        task, "blocked", actor_type="system", actor_id=_AUTO_ACTOR, reason=reason
    )
    record_org_event(
        db,
        org_id=task.org_id,
        event_type="business_run.step_failed",
        actor_type="system",
        actor_id=_AUTO_ACTOR,
        entity_type="shared_task",
        entity_id=task.id,
        payload={"run_task_id": task.id, "step": step, "child_status": child_status},
    )
    await db.commit()
    try:
        from aios.core.owner_notify import deliver_owner

        await deliver_owner(
            task.org_id,
            f"Business run {task.id} blocked at step {step}: step task {child_status}.",
            urgency="blocker",
            requires_ack=True,
        )
    except Exception:
        logger.exception("business run %s owner notification failed", task.id)


async def _advance_run_if_ready(
    db, task: SharedTask, spec: BusinessRunSpec, actor_id: str
) -> str:
    """Advance while the current step has delivered; stop at the first active/failed step."""
    run = (task.inputs or {}).get("business_run") or {}
    states = [s for s in (run.get("step_states") or []) if isinstance(s, dict)]
    if states:
        last = states[-1]
        child_id = last.get("task_id")
        child = await db.get(SharedTask, str(child_id)) if child_id else None
        if child is not None:
            if child.status in _STEP_FAILED:
                await _block_run(db, task, last.get("index"), child.status)
                return "blocked"
            if child.status not in _STEP_DELIVERED:
                return "waiting"

    # Consecutive business steps execute inline, so one pass may chain several.
    for _ in range(len(spec.steps) + 1):
        result = await advance_business_run(db, task.id, actor_id)
        if result.get("ok") is False:
            return "blocked" if result.get("status") == "blocked" else "failed"
        await db.commit()
        if result.get("status") in {"waiting", "dispatched", "completed"}:
            return str(result.get("status"))
    return "done"


async def advance_ready_business_runs(db, limit: int = 25) -> dict[str, int]:
    """Advance every approved run whose current step is done or not yet started.

    Runs are leased through their mission so two workers cannot dispatch the
    same step twice. Returns counters only; never raises for one bad run.
    """
    from aios.core.mission_orchestrator import (
        claim_mission_lease,
        release_mission_lease,
    )

    rows = (
        await db.execute(
            select(SharedTask)
            .where(SharedTask.status.in_(("new", "in_progress")))
            .order_by(SharedTask.created_at)
            .limit(max(1, min(limit, 200)))
        )
    ).scalars().all()

    summary = {"checked": 0, "advanced": 0, "blocked": 0}
    for task in rows:
        run = (task.inputs or {}).get("business_run")
        if not isinstance(run, dict) or not run.get("spec"):
            continue
        summary["checked"] += 1
        decision_id = run.get("decision_id")
        decision = await db.get(DecisionRecord, str(decision_id)) if decision_id else None
        if (
            decision is None
            or decision.org_id != task.org_id
            or decision.status != "approved"
            or not str(decision.decided_by or "").strip()
        ):
            continue
        try:
            spec = BusinessRunSpec.model_validate(run["spec"])
        except Exception:
            logger.warning("business run %s has an unreadable spec", task.id)
            continue

        mission_id = str(run.get("mission_id") or task.mission_id or "")
        owner = f"business-run:{task.id}"
        leased = False
        if mission_id:
            leased = await claim_mission_lease(db, mission_id, owner)
            if not leased:
                mission = await db.get(Mission, mission_id)
                if mission is None or mission.state not in MISSION_TERMINAL_STATES:
                    continue
        try:
            outcome = await _advance_run_if_ready(
                db, task, spec, decision.decided_by
            )
        except Exception:
            logger.exception("business run %s auto-advance failed", task.id)
            await db.rollback()
            outcome = "failed"
        finally:
            if leased:
                await release_mission_lease(db, mission_id, owner)
        if outcome == "blocked":
            summary["blocked"] += 1
        elif outcome not in {"waiting", "failed"}:
            summary["advanced"] += 1
    return summary

