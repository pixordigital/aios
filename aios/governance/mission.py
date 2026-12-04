"""Mission domain: durable objective, plan graph and validated lifecycle.

A mission is the unit of intent. Execution still happens in `SharedTask`; a
`MissionTask` is the graph node that points at one shared task. Mission state is
only ever changed through `transition_mission`, which enforces the roadmap
lifecycle, and every change appends a `MissionEvent`.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import JSON, Float, ForeignKey, Index, String, Text, event, inspect, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from aios.db.engine import Base
from aios.governance.ocp import Department, OrgGoal


def _uuid() -> str:
    import uuid

    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


MISSION_STATES: tuple[str, ...] = (
    "draft",
    "submitted",
    "evaluating",
    "planned",
    "awaiting_approval",
    "approved",
    "executing",
    "waiting",
    "blocked",
    "replanning",
    "completed",
    "failed",
    "cancelled",
    "expired",
)

MISSION_TERMINAL_STATES = ("completed", "failed", "cancelled", "expired")

# The roadmap lifecycle. Cancellation is allowed from every non-terminal state;
# expiry is system-owned and reachable from any non-terminal state.
MISSION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("submitted", "cancelled", "expired"),
    "submitted": ("evaluating", "cancelled", "expired"),
    "evaluating": ("planned", "blocked", "failed", "cancelled", "expired"),
    "planned": ("awaiting_approval", "cancelled", "expired"),
    "awaiting_approval": ("approved", "cancelled", "failed", "expired"),
    "approved": ("executing", "cancelled", "expired"),
    "executing": (
        "waiting", "blocked", "replanning", "completed", "failed", "cancelled", "expired",
    ),
    "waiting": (
        "executing", "blocked", "replanning", "completed", "failed", "cancelled", "expired",
    ),
    "blocked": ("replanning", "executing", "failed", "cancelled", "expired"),
    "replanning": ("planned", "awaiting_approval", "executing", "failed", "cancelled", "expired"),
    "completed": (),
    "failed": (),
    "cancelled": (),
    "expired": (),
}

MISSION_TASK_KINDS = ("agent", "business", "manual")
MISSION_RISK_CLASSES = ("low", "medium", "high", "critical")


class MissionTransitionError(ValueError):
    """Illegal mission state transition."""


class MissionTaskSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(default="", max_length=100)
    kind: Literal["agent", "business", "manual"] = "agent"
    name: str = Field(min_length=1, max_length=120)
    agent: str | None = None
    department: str | None = None
    instruction: str = ""
    expected_deliverable: str = ""
    adapter: str | None = None
    action: str | None = None
    payload: dict = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    parallel_group: str | None = Field(default=None, max_length=64)
    required_skills: list[str] = Field(default_factory=list)
    required_tools: list[str] = Field(default_factory=list)
    stage_contract: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{1,63}$")
    stage_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class MissionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_slug: str = Field(min_length=1, max_length=100)
    title: str = Field(default="", max_length=255)
    objective: str = Field(min_length=1)
    desired_outcome: str = ""
    success_criteria: list[str] = Field(default_factory=list)
    priority: int = Field(default=3, ge=1, le=5)
    origin: str = Field(default="human", max_length=30)
    trigger: dict = Field(default_factory=dict)
    department: str | None = Field(default=None, max_length=100)
    owner_type: str | None = Field(default=None, max_length=10)
    owner_id: str | None = Field(default=None, max_length=36)
    risk_class: Literal["low", "medium", "high", "critical"] = "low"
    budget: float | None = Field(default=None, ge=0)
    budget_currency: str = Field(default="USD", max_length=3)
    deadline: datetime | None = None
    goal_id: str | None = None
    tasks: list[MissionTaskSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_graph(self) -> "MissionSpec":
        keys: list[str] = []
        for index, task in enumerate(self.tasks):
            if not task.key:
                task.key = f"task-{index}"
            keys.append(task.key)
        if len(keys) != len(set(keys)):
            raise ValueError("mission task keys must be unique")
        allowed = set(keys)
        for task in self.tasks:
            unknown = [dep for dep in task.depends_on if dep not in allowed]
            if unknown:
                raise ValueError(f"task {task.key!r} depends on unknown tasks: {unknown}")
        # Cycle detection: DFS over declared dependencies.
        visiting: set[str] = set()
        done: set[str] = set()
        by_key = {t.key: t for t in self.tasks}

        def visit(key: str) -> None:
            if key in done:
                return
            if key in visiting:
                raise ValueError(f"mission task dependency cycle at {key!r}")
            visiting.add(key)
            for dep in by_key[key].depends_on:
                visit(dep)
            visiting.remove(key)
            done.add(key)

        for key in keys:
            visit(key)
        return self


class MissionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tasks: list[MissionTaskSpec] = Field(min_length=1)


def mission_plan_hash(spec: MissionSpec) -> str:
    """Canonical hash of the planned mission; stable for the same plan."""
    canonical = json.dumps(
        spec.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def can_transition_mission(current: str, target: str) -> bool:
    return target in MISSION_TRANSITIONS.get(current, ())


class Mission(Base, TimestampMixin):
    __tablename__ = "missions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    goal_id: Mapped[str | None] = mapped_column(ForeignKey("org_goals.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    objective: Mapped[str] = mapped_column(Text, default="")
    desired_outcome: Mapped[str] = mapped_column(Text, default="")
    success_criteria: Mapped[list] = mapped_column(JSON, default=list)
    priority: Mapped[int] = mapped_column(default=3)
    origin: Mapped[str] = mapped_column(String(30), default="human")
    trigger: Mapped[dict] = mapped_column(JSON, default=dict)
    department_id: Mapped[str | None] = mapped_column(
        ForeignKey("departments.id"), nullable=True
    )
    owner_type: Mapped[str | None] = mapped_column(String(10), nullable=True)
    owner_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    risk_class: Mapped[str] = mapped_column(String(20), default="low")
    budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    budget_currency: Mapped[str] = mapped_column(String(3), default="USD")
    deadline: Mapped[datetime | None] = mapped_column(nullable=True)
    state: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    outcome_evidence: Mapped[list] = mapped_column(JSON, default=list)
    plan_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (Index("ix_mission_org_state", "org_id", "state"),)


class MissionTask(Base, TimestampMixin):
    __tablename__ = "mission_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    mission_id: Mapped[str] = mapped_column(ForeignKey("missions.id"), index=True)
    shared_task_id: Mapped[str | None] = mapped_column(
        ForeignKey("shared_tasks.id"), nullable=True, index=True
    )
    task_key: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(255), default="")
    kind: Mapped[str] = mapped_column(String(20), default="agent")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    department_id: Mapped[str | None] = mapped_column(
        ForeignKey("departments.id"), nullable=True
    )
    instruction: Mapped[str] = mapped_column(Text, default="")
    expected_deliverable: Mapped[str] = mapped_column(Text, default="")
    adapter: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    depends_on: Mapped[list] = mapped_column(JSON, default=list)
    parallel_group: Mapped[str | None] = mapped_column(String(64), nullable=True)
    required_skills: Mapped[list] = mapped_column(JSON, default=list)
    required_tools: Mapped[list] = mapped_column(JSON, default=list)
    stage_contract: Mapped[str | None] = mapped_column(String(128), nullable=True)
    stage_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt: Mapped[int] = mapped_column(default=0)
    outcome_evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        Index("ix_mission_task_mission_key", "mission_id", "task_key"),
    )


class MissionEvent(Base, TimestampMixin):
    __tablename__ = "mission_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    mission_id: Mapped[str] = mapped_column(ForeignKey("missions.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(80), default="")
    from_state: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(30), nullable=True)
    actor_type: Mapped[str | None] = mapped_column(String(10), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


# --- Lifecycle ----------------------------------------------------------------


def mission_event(
    mission: Mission,
    *,
    event_type: str,
    from_state: str | None = None,
    to_state: str | None = None,
    actor_type: str | None = None,
    actor_id: str | None = None,
    reason: str = "",
    payload: dict | None = None,
) -> MissionEvent:
    return MissionEvent(
        org_id=mission.org_id,
        mission_id=mission.id,
        event_type=event_type,
        from_state=from_state,
        to_state=to_state,
        actor_type=actor_type,
        actor_id=actor_id,
        reason=reason,
        payload=payload or {},
    )


def transition_mission(
    mission: Mission,
    target: str,
    *,
    actor_type: str = "system",
    actor_id: str = "",
    reason: str = "",
    db=None,
    payload: dict | None = None,
) -> Mission:
    """Apply one legal state change. Direct writes are rejected on flush."""
    if target not in MISSION_STATES:
        raise MissionTransitionError(f"unknown mission state {target!r}")
    if not can_transition_mission(mission.state, target):
        raise MissionTransitionError(
            f"illegal mission transition {mission.state} -> {target}"
        )
    previous = mission.state
    mission.state = target
    # The flush guard accepts a multi-hop walk only if every hop went through
    # this helper in the current session.
    path = mission.__dict__.setdefault("_mission_pending_path", [])
    if not path or path[-1] != previous:
        if previous in path:
            del path[path.index(previous) + 1:]
        else:
            path.append(previous)
    path.append(target)
    if db is not None:
        db.add(
            mission_event(
                mission,
                event_type="mission.transitioned",
                from_state=previous,
                to_state=target,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=reason,
                payload=payload,
            )
        )
    return mission


def walk_mission_to(
    mission: Mission,
    target: str,
    *,
    actor_type: str = "system",
    actor_id: str = "",
    reason: str = "",
    db=None,
) -> Mission:
    """Walk the legal graph to `target` instead of forcing a state jump.

    No per-hop flush: the session guard accepts a walk whose hops all went
    through `transition_mission`. This keeps SQLite write locks out of the
    pre-side-effect window.
    """
    if mission.state == target:
        return mission
    for nxt in _mission_path(mission.state, target):
        transition_mission(
            mission, nxt, actor_type=actor_type, actor_id=actor_id, reason=reason, db=db
        )
    return mission


async def awalk_mission_to(
    mission: Mission,
    target: str,
    *,
    actor_type: str = "system",
    actor_id: str = "",
    reason: str = "",
    db=None,
) -> Mission:
    return walk_mission_to(
        mission, target, actor_type=actor_type, actor_id=actor_id, reason=reason, db=db
    )


def _mission_path(current: str, target: str) -> list[str]:
    queue: deque[list[str]] = deque([[current]])
    seen = {current}
    path: list[str] | None = None
    while queue and path is None:
        node = queue.popleft()
        for nxt in MISSION_TRANSITIONS.get(node[-1], ()):
            if nxt == target:
                path = node + [nxt]
                break
            if nxt not in seen:
                seen.add(nxt)
                queue.append(node + [nxt])
    if path is None:
        raise MissionTransitionError(f"no legal mission path {current} -> {target}")
    return path[1:]


# Any ORM flush that changes Mission.state outside the transition helper fails
# closed. Creation is exempt because it is not yet persisted.
@event.listens_for(Session, "before_flush")
def _validate_mission_state_changes(session, context, instances) -> None:
    for obj in session.dirty:
        if not isinstance(obj, Mission):
            continue
        history = inspect(obj).attrs.state.history
        if not history.has_changes():
            continue
        old = history.deleted[0] if history.deleted else None
        new = history.added[0] if history.added else obj.state
        if old is None or old == new:
            continue
        path = obj.__dict__.get("_mission_pending_path") or []
        if old in path and new in path[path.index(old) + 1:]:
            continue
        if not can_transition_mission(str(old), str(new)):
            raise MissionTransitionError(f"illegal mission transition {old} -> {new}")


# --- Persistence helpers ------------------------------------------------------


def _task_row(mission: Mission, task: MissionTaskSpec, department_id: str | None) -> MissionTask:
    return MissionTask(
        org_id=mission.org_id,
        mission_id=mission.id,
        task_key=task.key,
        title=task.name,
        kind=task.kind,
        agent=task.agent,
        department_id=department_id,
        instruction=task.instruction,
        expected_deliverable=task.expected_deliverable,
        adapter=task.adapter,
        action=task.action,
        payload=dict(task.payload or {}),
        depends_on=list(task.depends_on),
        parallel_group=task.parallel_group,
        required_skills=list(task.required_skills),
        required_tools=list(task.required_tools),
        stage_contract=task.stage_contract,
        stage_fingerprint=task.stage_fingerprint,
    )


async def _department_id(db, org_id: str, slug: str | None) -> str | None:
    if not slug:
        return None
    dept = (
        await db.execute(
            select(Department).where(Department.org_id == org_id, Department.slug == slug)
        )
    ).scalars().first()
    if dept is None:
        raise ValueError(f"unknown department slug: {slug!r}")
    return dept.id


async def create_mission(
    db,
    spec: MissionSpec,
    actor_id: str,
    *,
    org_id: str | None = None,
    actor_type: str = "human",
) -> Mission:
    """Create a draft mission plus its task graph. Caller owns the commit."""
    if org_id is None:
        from aios.db.models import Organization

        org = (
            await db.execute(select(Organization).where(Organization.slug == spec.org_slug))
        ).scalars().first()
        if org is None:
            raise ValueError(f"unknown organization slug: {spec.org_slug!r}")
        org_id = org.id

    goal_id = None
    if spec.goal_id:
        goal = await db.get(OrgGoal, spec.goal_id)
        if goal is None or goal.org_id != org_id:
            raise ValueError("goal does not belong to the organization")
        goal_id = goal.id

    department_id = await _department_id(db, org_id, spec.department)
    mission = Mission(
        org_id=org_id,
        goal_id=goal_id,
        title=spec.title or spec.objective[:255],
        objective=spec.objective,
        desired_outcome=spec.desired_outcome,
        success_criteria=list(spec.success_criteria),
        priority=spec.priority,
        origin=spec.origin,
        trigger=dict(spec.trigger),
        department_id=department_id,
        owner_type=spec.owner_type or "human",
        owner_id=spec.owner_id or actor_id,
        risk_class=spec.risk_class,
        budget=spec.budget,
        budget_currency=spec.budget_currency,
        deadline=spec.deadline,
        state="draft",
        plan_hash=mission_plan_hash(spec),
    )
    db.add(mission)
    await db.flush()
    db.add(mission_event(
        mission, event_type="mission.created", to_state="draft",
        actor_type=actor_type, actor_id=actor_id,
        payload={"origin": spec.origin, "tasks": len(spec.tasks)},
    ))
    await _add_tasks(db, mission, spec.tasks, org_id)
    if spec.tasks:
        await awalk_mission_to(
            mission, "planned", actor_type=actor_type, actor_id=actor_id,
            reason="mission created with a plan", db=db,
        )
    return mission


async def _add_tasks(db, mission: Mission, tasks: list[MissionTaskSpec], org_id: str) -> list[MissionTask]:
    rows: list[MissionTask] = []
    for task in tasks:
        department_id = await _department_id(db, org_id, task.department)
        row = _task_row(mission, task, department_id)
        db.add(row)
        rows.append(row)
    if rows:
        await db.flush()
    return rows


async def load_mission_tasks(db, mission_id: str) -> list[MissionTask]:
    return (
        await db.execute(
            select(MissionTask)
            .where(MissionTask.mission_id == mission_id)
            .order_by(MissionTask.created_at, MissionTask.id)
        )
    ).scalars().all()


async def replan_mission(
    db,
    mission: Mission,
    tasks: list[MissionTaskSpec],
    *,
    actor_id: str,
    actor_type: str = "human",
    reason: str = "",
) -> list[MissionTask]:
    """Replace the plan while keeping history; only legal replan states."""
    if not tasks:
        raise ValueError("replan requires at least one task")
    if mission.state in MISSION_TERMINAL_STATES:
        raise MissionTransitionError(f"mission is terminal: {mission.state}")
    if mission.state not in {
        "draft", "submitted", "evaluating", "planned", "executing", "waiting",
        "blocked", "replanning",
    }:
        raise MissionTransitionError(
            f"mission cannot be replanned from state {mission.state}"
        )
    start_state = mission.state
    # Reuse the graph validator without resolving org/goal side effects.
    validated = MissionSpec(
        org_slug="replan",
        objective=mission.objective or "replan",
        tasks=tasks,
    )
    old = await load_mission_tasks(db, mission.id)
    for row in old:
        if row.status not in {"completed", "failed", "cancelled", "superseded"}:
            row.status = "superseded"
    if mission.state in {"executing", "waiting", "blocked"}:
        transition_mission(
            mission, "replanning", actor_type=actor_type, actor_id=actor_id,
            reason=reason or "replan requested", db=db,
        )
    await _add_tasks(db, mission, validated.tasks, mission.org_id)
    if mission.state != "planned":
        await awalk_mission_to(
            mission, "planned", actor_type=actor_type, actor_id=actor_id,
            reason=reason or "plan replaced", db=db,
        )
    db.add(mission_event(
        mission, event_type="mission.replanned", from_state=start_state, to_state="planned",
        actor_type=actor_type, actor_id=actor_id, reason=reason,
        payload={"tasks": len(validated.tasks)},
    ))
    return await load_mission_tasks(db, mission.id)


async def cancel_mission(
    db,
    mission: Mission,
    *,
    actor_id: str,
    actor_type: str = "human",
    reason: str = "",
) -> Mission:
    transition_mission(
        mission, "cancelled", actor_type=actor_type, actor_id=actor_id,
        reason=reason or "cancelled", db=db,
    )
    return mission


def mission_to_dict(mission: Mission, tasks: list[MissionTask] | None = None) -> dict[str, Any]:
    payload = {
        "id": mission.id,
        "org_id": mission.org_id,
        "goal_id": mission.goal_id,
        "title": mission.title,
        "objective": mission.objective,
        "desired_outcome": mission.desired_outcome,
        "success_criteria": mission.success_criteria or [],
        "priority": mission.priority,
        "origin": mission.origin,
        "trigger": mission.trigger or {},
        "department_id": mission.department_id,
        "owner_type": mission.owner_type,
        "owner_id": mission.owner_id,
        "risk_class": mission.risk_class,
        "budget": mission.budget,
        "budget_currency": mission.budget_currency,
        "deadline": mission.deadline.isoformat() if mission.deadline else None,
        "state": mission.state,
        "outcome_evidence": mission.outcome_evidence or [],
        "plan_hash": mission.plan_hash,
        "created_at": mission.created_at.isoformat() if mission.created_at else None,
        "updated_at": mission.updated_at.isoformat() if mission.updated_at else None,
    }
    if tasks is not None:
        payload["tasks"] = [
            {
                "id": t.id,
                "task_key": t.task_key,
                "shared_task_id": t.shared_task_id,
                "title": t.title,
                "kind": t.kind,
                "status": t.status,
                "agent": t.agent,
                "department_id": t.department_id,
                "instruction": t.instruction,
                "expected_deliverable": t.expected_deliverable,
                "adapter": t.adapter,
                "action": t.action,
                "payload": t.payload or {},
                "depends_on": t.depends_on or [],
                "parallel_group": t.parallel_group,
                "required_skills": t.required_skills or [],
                "required_tools": t.required_tools or [],
                "attempt": t.attempt,
                "outcome_evidence": t.outcome_evidence or {},
            }
            for t in tasks
        ]
    return payload


def mission_status_to_dict(
    mission: Mission,
    tasks: list[MissionTask] | None = None,
    events: list[MissionEvent] | None = None,
) -> dict[str, Any]:
    """Read-only rollup for the executive mission control view.

    Reuses mission_to_dict (mission + task graph) and adds the status slice an
    owner actually watches: task counts per status, blocked task keys and the
    recent mission event trail. No state changes happen here.
    """
    task_rows = tasks or []
    task_counts: dict[str, int] = {}
    for t in task_rows:
        task_counts[t.status] = task_counts.get(t.status, 0) + 1
    blocked_task_keys = [t.task_key for t in task_rows if t.status == "blocked"]
    recent_events = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "from_state": e.from_state,
            "to_state": e.to_state,
            "actor_type": e.actor_type,
            "actor_id": e.actor_id,
            "reason": e.reason,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in (events or [])[:20]
    ]
    payload = mission_to_dict(mission, task_rows)
    payload["task_counts"] = task_counts
    payload["blocked_task_keys"] = blocked_task_keys
    payload["recent_events"] = recent_events
    return payload
