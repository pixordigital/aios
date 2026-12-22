"""Mission orchestrator: plan, authorize, dispatch, collect, evaluate.

Execution stays in `SharedTask`. This module only owns the mission plan graph:
it turns a mission into shared tasks, dispatches those whose dependencies are
terminal, and folds the shared-task result back into the mission. Every tick
re-derives state from the database; nothing lives in memory between ticks.

Leases are stored in `missions.extra_data["_lease"]` and claimed with a
compare-and-swap on `updated_at`. A tick that loses the CAS does nothing, so two
workers can never orchestrate the same mission.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update

from aios.core.kpi_instrumentation import (
    record_mission_cost,
    record_mission_exception,
    record_mission_hours_saved,
    record_mission_outcome,
)
from aios.core.mission_verifier import (
    ATTEMPT_CAP,
    criteria_for,
    verify_deliverable,
)
from aios.db.models import Agent, PendingAction, UsageAttribution
from aios.governance.mission import (
    MISSION_TERMINAL_STATES,
    Mission,
    MissionSpec,
    MissionTask,
    MissionTaskSpec,
    awalk_mission_to,
    create_mission,
    load_mission_tasks,
    mission_event,
    replan_mission,
)
from aios.governance.ocp import SharedTask, transition_task

logger = logging.getLogger(__name__)

MISSION_TASK_DONE = {"completed", "superseded"}
MISSION_TASK_TERMINAL = MISSION_TASK_DONE | {"failed", "cancelled"}
ACTIVE_MISSION_STATES = ("executing", "waiting")
LEASE_KEY = "_lease"
DEFAULT_LEASE_SECONDS = 120


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value: datetime) -> str:
    return value.replace(tzinfo=None).isoformat()


def _lease(mission: Mission) -> dict:
    value = (mission.extra_data or {}).get(LEASE_KEY)
    return value if isinstance(value, dict) else {}


async def claim_mission_lease(
    db, mission_id: str, owner: str, ttl_seconds: int = DEFAULT_LEASE_SECONDS
) -> bool:
    """CAS claim. False when another live worker owns the mission."""
    mission = await db.get(Mission, mission_id)
    if mission is None or mission.state in MISSION_TERMINAL_STATES:
        return False
    lease = _lease(mission)
    expires_raw = str(lease.get("expires_at") or "")
    if lease.get("owner") and lease.get("owner") != owner and expires_raw:
        try:
            expires = datetime.fromisoformat(expires_raw)
        except ValueError:
            expires = _now() - timedelta(seconds=1)
        if expires > _now():
            return False

    previous_updated = mission.updated_at
    extra = dict(mission.extra_data or {})
    extra[LEASE_KEY] = {
        "owner": owner,
        "expires_at": _iso(_now() + timedelta(seconds=max(1, ttl_seconds))),
    }
    result = await db.execute(
        update(Mission)
        .where(Mission.id == mission.id, Mission.updated_at == previous_updated)
        .values(extra_data=extra)
    )
    await db.commit()
    if result.rowcount != 1:
        return False
    await db.refresh(mission)
    return True


async def release_mission_lease(db, mission_id: str, owner: str) -> None:
    mission = await db.get(Mission, mission_id)
    if mission is None:
        return
    lease = _lease(mission)
    if lease.get("owner") != owner:
        return
    extra = dict(mission.extra_data or {})
    extra.pop(LEASE_KEY, None)
    await db.execute(
        update(Mission).where(Mission.id == mission.id).values(extra_data=extra)
    )
    await db.commit()


def _shared_task_status(mission_task: MissionTask) -> str | None:
    """Map the OCP execution state onto the mission task state.

    `review` is treated as a produced deliverable: a human still reviews the
    shared task, but dependents no longer need to wait for that review. This is
    recorded in the evidence as `needs_review` rather than silently dropped.
    """
    return {
        "new": "queued",
        "triage": "queued",
        "ready": "dispatched",
        "in_progress": "running",
        "blocked": "blocked",
        "review": "completed",
        "completed": "completed",
        "cancelled": "cancelled",
    }.get(mission_task.status)


def _policy_owns_review(shared) -> bool:
    """True while an execution-policy agent stage owns the deliverable.

    `review` normally maps to a completed mission task (human still checks
    later); with a pending agent stage or an executor resume in flight the
    deliverable is not settled yet, so collect must keep it running and
    must not run _verify against it.
    """
    st = getattr(shared, "execution_state", None)
    if not isinstance(st, dict):
        return False
    return st.get("status") == "pending" or bool(st.get("resume_executor"))


class MissionOrchestrator:
    def __init__(self, db, mission: Mission):
        self.db = db
        self.mission = mission

    async def _spent_cost(self) -> float:
        """Sum attributed LLM cost for this mission.

        Recomputed from `usage_attributions` every tick, never incremented: a
        retried step or a replayed tick cannot double-charge the budget.
        """
        stmt = select(UsageAttribution).where(
            UsageAttribution.org_id == self.mission.org_id
        )
        if self.mission.created_at is not None:
            stmt = stmt.where(
                UsageAttribution.date >= self.mission.created_at.date().isoformat()
            )
        rows = (await self.db.execute(stmt.limit(2000))).scalars().all()
        # shortcut: 2000-row scan window per org per tick; add an indexed
        # mission_id column if an org's daily usage volume outgrows it.
        total = sum(
            float(row.cost_usd or 0)
            for row in rows
            if str((row.attribution or {}).get("mission_id") or "") == self.mission.id
        )
        return round(total, 6)

    async def evaluate(self) -> dict[str, Any]:
        """Refuse to run a mission whose deadline or budget is already spent."""
        mission = self.mission
        now = _now()
        if mission.deadline is not None and mission.deadline < now:
            if mission.state not in MISSION_TERMINAL_STATES:
                try:
                    await awalk_mission_to(
                        mission, "expired", reason="mission deadline passed", db=self.db
                    )
                except ValueError:
                    return {"ok": False, "blocked": "deadline", "state": mission.state}
            return {"ok": False, "blocked": "deadline", "state": mission.state}

        spent = await self._spent_cost()
        extra = dict(mission.extra_data or {})
        if extra.get("spent") != spent:
            extra["spent"] = spent
            mission.extra_data = extra
        if mission.budget is not None and spent >= float(mission.budget):
            if mission.state not in {"blocked", "failed", "cancelled", "expired", "completed"}:
                try:
                    await awalk_mission_to(
                        mission, "blocked", reason="mission budget exhausted", db=self.db
                    )
                except ValueError:
                    pass
            return {"ok": False, "blocked": "budget", "state": mission.state}
        return {"ok": True, "state": mission.state}

    async def plan(self, actor_id: str) -> list[MissionTask]:
        """Deterministic plan from the goal; never an LLM freehand plan."""
        existing = await load_mission_tasks(self.db, self.mission.id)
        if existing:
            return existing

        from aios.core.goal_planner import plan_from_goal

        if not self.mission.goal_id:
            raise ValueError("mission has no goal to plan from")
        run_spec = await plan_from_goal(self.db, self.mission.goal_id, actor_id)
        tasks = [
            MissionTaskSpec(
                key=f"step-{index}",
                kind=step.kind,
                name=step.name,
                agent=step.agent,
                department=step.department,
                instruction=step.instruction,
                expected_deliverable=step.expected_deliverable,
                adapter=step.adapter,
                action=step.action,
                payload=dict(step.payload or {}),
                depends_on=[f"step-{index - 1}"] if index else [],
            )
            for index, step in enumerate(run_spec.steps)
        ]
        if not tasks:
            raise ValueError("goal produced no executable steps")
        await replan_mission(
            self.db, self.mission, tasks, actor_id=actor_id,
            actor_type="system", reason="deterministic goal plan",
        )
        return await load_mission_tasks(self.db, self.mission.id)

    def authorize(self) -> tuple[bool, str]:
        """Only an approved mission may dispatch. No self-approval here."""
        if self.mission.state in {"approved", "executing", "waiting"}:
            return True, ""
        return False, f"mission state {self.mission.state} is not authorized to execute"

    async def _resolve_owner(self, task: MissionTask) -> tuple[str, str | None]:
        if task.kind == "manual":
            return "human", self.mission.owner_id
        if task.agent:
            agent = (
                await self.db.execute(
                    select(Agent).where(
                        Agent.org_id == self.mission.org_id,
                        Agent.name == task.agent,
                        Agent.status == "active",
                    )
                )
            ).scalars().first()
            if agent is not None:
                return "agent", agent.id
        if task.department_id:
            return "agent", None
        return "human", self.mission.owner_id

    async def dispatch(self, actor_id: str = "", actor_type: str = "system") -> list[str]:
        """Create shared tasks for every runnable mission task.

        Independent tasks are all dispatched in one pass; dependents stay
        pending until every dependency is terminal.
        """
        allowed, _reason = self.authorize()
        if not allowed:
            return []
        tasks = await load_mission_tasks(self.db, self.mission.id)
        by_key = {t.task_key: t for t in tasks}
        dispatched: list[str] = []
        for task in tasks:
            if task.status != "pending" or task.shared_task_id:
                continue
            deps = [by_key[key] for key in (task.depends_on or []) if key in by_key]
            if any(dep.status not in MISSION_TASK_TERMINAL for dep in deps):
                continue

            # Business side effects still run through the controlled adapter
            # boundary (Batch 5). Refuse rather than hide one behind a human task.
            if task.kind == "business":
                task.status = "blocked"
                task.outcome_evidence = {
                    "blocked_reason": "business task requires controlled adapter execution",
                    "adapter": task.adapter,
                    "action": task.action,
                }
                self.db.add(
                    mission_event(
                        self.mission,
                        event_type="mission.task_blocked",
                        actor_type=actor_type,
                        actor_id=actor_id,
                        payload={"task_key": task.task_key, "reason": "adapter boundary"},
                    )
                )
                continue

            owner_type, owner_id = await self._resolve_owner(task)
            _mission_vis = (self.mission.extra_data or {}).get("visibility")
            _permissions = (
                {"visibility": "private",
                 "agent_ids": [str(x) for x in (_mission_vis.get("agent_ids") or [])],
                 "user_ids": [str(x) for x in (_mission_vis.get("user_ids") or [])]}
                if isinstance(_mission_vis, dict) and _mission_vis.get("visibility") == "private"
                else {}
            )
            shared = SharedTask(
                id=str(uuid.uuid4()),
                org_id=self.mission.org_id,
                mission_id=self.mission.id,
                title=task.title or self.mission.title,
                objective=task.instruction or self.mission.objective,
                status="triage",
                priority=self.mission.priority,
                responsible_department_id=task.department_id,
                owner_type=owner_type,
                owner_id=owner_id,
                expected_deliverable=task.expected_deliverable,
                permissions=_permissions,
                inputs={
                    "mission_id": self.mission.id,
                    "mission_task_key": task.task_key,
                    "idempotency_key": (
                        f"mission:{self.mission.id}:{task.task_key}:{task.attempt + 1}"
                    ),
                },
            )
            self.db.add(shared)
            await self.db.flush()
            transition_task(
                shared, "ready", actor_type, actor_id,
                reason="dispatched by mission orchestrator",
            )
            task.shared_task_id = shared.id
            task.status = "dispatched"
            task.attempt = int(task.attempt or 0) + 1
            self.db.add(
                mission_event(
                    self.mission,
                    event_type="mission.task_dispatched",
                    actor_type=actor_type,
                    actor_id=actor_id,
                    payload={
                        "task_key": task.task_key,
                        "shared_task_id": shared.id,
                        "attempt": task.attempt,
                        "stage_id": task.stage_contract,
                        "stage_fingerprint": task.stage_fingerprint,
                    },
                )
            )
            # Imported lazily so the dispatch seam stays monkeypatchable.
            from aios.api.ocp import _dispatch_task_if_agent

            await _dispatch_task_if_agent(shared, self.mission.org_id)
            dispatched.append(task.task_key)
        return dispatched

    async def _verify(self, task: MissionTask, shared: SharedTask) -> bool:
        """Gate a `review` deliverable; False means it was retried or blocked."""
        verdict = await verify_deliverable(self.mission, task, shared)
        attempts = int(task.attempt or 0)
        task.outcome_evidence = {
            **(task.outcome_evidence or {}),
            "verification": {
                "ok": verdict.ok,
                "source": verdict.source,
                "reason": verdict.reason[:500],
                "attempt": attempts,
            },
        }
        if verdict.ok:
            return True
        self.db.add(
            mission_event(
                self.mission,
                event_type="mission.task_verification_failed",
                actor_type="system",
                actor_id="",
                payload={
                    "task_key": task.task_key,
                    "attempt": attempts,
                    "source": verdict.source,
                    "reason": verdict.reason[:300],
                },
            )
        )
        if attempts >= ATTEMPT_CAP:
            await self._block_failed_task(task, shared, verdict)
        else:
            await self._retry_task(task, shared, verdict)
        return False

    async def _retry_task(
        self, task: MissionTask, shared: SharedTask, verdict
    ) -> None:
        """One more bounded attempt: reuse the task, feed the failure back."""
        task.attempt = int(task.attempt or 0) + 1
        task.status = "dispatched"
        if shared.status == "review":
            # review has no direct `ready` edge: review -> in_progress -> blocked -> ready.
            transition_task(
                shared, "in_progress", "system", "mission_verifier", "verification failed"
            )
            transition_task(
                shared, "blocked", "system", "mission_verifier", "verification failed"
            )
            transition_task(
                shared, "ready", "system", "mission_verifier", "verification retry"
            )
            _st = getattr(shared, "execution_state", None)
            if isinstance(_st, dict) and _st.get("executor_agent_id"):
                # Policy routing may have overwritten the owner with a
                # reviewer/human; a verification retry belongs to the executor.
                shared.owner_type = "agent"
                shared.owner_id = _st["executor_agent_id"]
                shared.execution_state = {**_st, "resume_executor": False}
        shared.blocked_reason = ""
        shared.inputs = {
            **(shared.inputs or {}),
            "verification_feedback": {
                "attempt": task.attempt,
                "reason": verdict.reason[:500],
                "criteria": criteria_for(self.mission, task),
            },
        }
        self.db.add(shared)
        self.db.add(
            mission_event(
                self.mission,
                event_type="mission.task_retried",
                actor_type="system",
                actor_id="",
                payload={"task_key": task.task_key, "attempt": task.attempt},
            )
        )
        from aios.api.ocp import _dispatch_task_if_agent

        await _dispatch_task_if_agent(shared, shared.org_id)

    async def _block_failed_task(
        self, task: MissionTask, shared: SharedTask, verdict
    ) -> None:
        attempts = int(task.attempt or 0)
        reason = f"verification failed {attempts}x: {verdict.reason[:300]}"
        task.status = "blocked"
        task.outcome_evidence = {
            **(task.outcome_evidence or {}),
            "blocked_reason": reason,
        }
        if shared.status == "review":
            transition_task(shared, "in_progress", "system", "mission_verifier", reason)
            transition_task(shared, "blocked", "system", "mission_verifier", reason)
        shared.blocked_reason = reason
        self.db.add(shared)
        self.db.add(
            mission_event(
                self.mission,
                event_type="mission.task_blocked",
                actor_type="system",
                actor_id="",
                reason=reason,
                payload={"task_key": task.task_key, "reason": reason},
            )
        )
        try:
            from aios.core.owner_notify import deliver_owner

            await deliver_owner(
                self.mission.org_id,
                f"Mission {self.mission.title or self.mission.id} task "
                f"{task.task_key} blocked after {attempts} verification attempts: "
                f"{verdict.reason[:200]}",
                urgency="blocker",
                requires_ack=True,
            )
        except Exception:
            logger.exception(
                "mission %s blocked-task owner notification failed", self.mission.id
            )

    async def collect(self, actor_id: str = "", actor_type: str = "system") -> dict[str, int]:
        """Fold shared-task state back into the mission graph."""
        tasks = await load_mission_tasks(self.db, self.mission.id)
        counts = {"completed": 0, "blocked": 0, "active": 0, "pending": 0}
        for task in tasks:
            if task.status in MISSION_TASK_TERMINAL:
                counts["completed" if task.status in MISSION_TASK_DONE else "blocked"] += 1
                continue
            if not task.shared_task_id:
                counts["pending"] += 1
                continue
            shared = await self.db.get(SharedTask, task.shared_task_id)
            if shared is None:
                counts["pending"] += 1
                continue
            mapped = _shared_task_status(shared)
            if shared.status == "review" and _policy_owns_review(shared):
                mapped = "running"
            if mapped is not None and mapped != task.status:
                if shared.status == "review" and not _policy_owns_review(shared) and task.status not in MISSION_TASK_TERMINAL:
                    await self._verify(task, shared)
                    # A retry leaves the shared task ready; a block leaves it blocked.
                    mapped = _shared_task_status(shared)
                if mapped is not None and mapped != task.status:
                    task.status = mapped
                    task.outcome_evidence = {
                        **(task.outcome_evidence or {}),
                        "shared_task_id": shared.id,
                        "shared_status": shared.status,
                        "needs_review": shared.status == "review",
                        "run": (shared.inputs or {}).get("ocp_last_run", {}),
                    }
                    self.db.add(
                        mission_event(
                            self.mission,
                            event_type="mission.task_collected",
                            actor_type=actor_type,
                            actor_id=actor_id,
                            payload={
                                "task_key": task.task_key,
                                "shared_status": shared.status,
                                "status": task.status,
                            },
                        )
                    )
            if task.status in MISSION_TASK_TERMINAL:
                counts["completed" if task.status in MISSION_TASK_DONE else "blocked"] += 1
            elif task.status == "blocked":
                counts["blocked"] += 1
            else:
                counts["active"] += 1
        return counts

    async def evaluate_outcome(self, actor_id: str = "", actor_type: str = "system") -> dict[str, Any]:
        """Complete, fail or block the mission from the collected graph."""
        tasks = await load_mission_tasks(self.db, self.mission.id)
        if not tasks:
            return {"ok": False, "reason": "mission has no tasks", "state": self.mission.state}
        done = [t for t in tasks if t.status in MISSION_TASK_DONE]
        failed = [t for t in tasks if t.status in {"failed", "cancelled"}]
        blocked = [t for t in tasks if t.status == "blocked"]

        evidence = {
            "kind": "mission_graph",
            "tasks": len(tasks),
            "completed": len(done),
            "failed": len(failed),
            "blocked": len(blocked),
            "collected_at": _iso(_now()),
        }
        if failed:
            transitioned = True
            try:
                await awalk_mission_to(
                    self.mission, "failed", actor_type=actor_type, actor_id=actor_id,
                    reason="mission task failed", db=self.db,
                )
            except ValueError:
                transitioned = False
            self.mission.outcome_evidence = [*(self.mission.outcome_evidence or []), evidence]
            if transitioned and self.mission.state == "failed":
                # Batch 9: terminal mission outcome + exception events, real task outcomes only.
                record_mission_outcome(
                    mission_id=self.mission.id,
                    org_id=self.mission.org_id,
                    outcome="failed",
                    success=0.0,
                )
                for task in failed:
                    record_mission_exception(
                        mission_id=self.mission.id,
                        org_id=self.mission.org_id,
                        error=f"task:{task.task_key}",
                    )
            return {"ok": False, "state": self.mission.state, "failed": len(failed)}

        if len(done) == len(tasks):
            transitioned = True
            try:
                await awalk_mission_to(
                    self.mission, "completed", actor_type=actor_type, actor_id=actor_id,
                    reason="all mission tasks completed", db=self.db,
                )
            except ValueError:
                transitioned = False
            self.mission.outcome_evidence = [*(self.mission.outcome_evidence or []), evidence]
            if transitioned and self.mission.state == "completed":
                # Batch 9: mission success derived from terminal state + collected evidence.
                success: float | None = 1.0 if not failed and len(done) == len(tasks) else None
                record_mission_outcome(
                    mission_id=self.mission.id,
                    org_id=self.mission.org_id,
                    outcome="completed",
                    success=success,
                )
                spent = (self.mission.extra_data or {}).get("spent")
                cost_usd = float(spent) if spent is not None else None
                record_mission_cost(
                    mission_id=self.mission.id,
                    org_id=self.mission.org_id,
                    cost_usd=cost_usd,
                )
                # Hours-saved KPI (proposed definition): realized hours of the
                # completed mission (created_at -> collected_at).
                record_mission_hours_saved(
                    mission_id=self.mission.id,
                    org_id=self.mission.org_id,
                    created_at=self.mission.created_at,
                    completed_at=evidence.get("collected_at"),
                )
            return {"ok": True, "state": self.mission.state}

        if blocked and not any(t.status in {"dispatched", "running"} for t in tasks):
            try:
                await awalk_mission_to(
                    self.mission, "blocked", actor_type=actor_type, actor_id=actor_id,
                    reason="mission task blocked", db=self.db,
                )
            except ValueError:
                pass
            return {"ok": False, "state": self.mission.state, "blocked": len(blocked)}

        return {"ok": True, "state": self.mission.state, "pending": len(tasks) - len(done)}


async def dispatch_ready_tasks(
    db, mission: Mission, actor_id: str = "", actor_type: str = "system"
) -> list[str]:
    return await MissionOrchestrator(db, mission).dispatch(actor_id, actor_type)


async def collect_results(
    db, mission: Mission, actor_id: str = "", actor_type: str = "system"
) -> dict[str, int]:
    return await MissionOrchestrator(db, mission).collect(actor_id, actor_type)


async def invalidate_mission_task(
    db, mission: Mission, task_key: str, *, reason: str = "stage artifact version changed",
) -> list[str]:
    """Controlled rerun: reset transitive dependents of a task after its artifact version changed.

    The changed task itself already ran under the new artifact version; only its
    dependents must rerun. Invalidated tasks go back to `pending` with the shared
    task link cleared, so the next dispatch pass recreates them (attempt bumps).
    Returns the invalidated task keys, in dependency order.
    """
    tasks = {t.task_key: t for t in await load_mission_tasks(db, mission.id)}
    if task_key not in tasks:
        return []
    dependents: dict[str, list[str]] = {}
    for task in tasks.values():
        for dep in task.depends_on or []:
            dependents.setdefault(dep, []).append(task.task_key)

    invalidated: list[str] = []
    stack = list(dependents.get(task_key, []))
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        task = tasks.get(current)
        if task is None or task.status in MISSION_TASK_TERMINAL:
            continue
        task.status = "pending"
        task.shared_task_id = None
        task.outcome_evidence = {
            **(task.outcome_evidence or {}),
            "invalidated": True,
            "invalidated_reason": reason,
        }
        db.add(task)
        invalidated.append(current)
        stack.extend(dependents.get(current, []))
    for key in invalidated:
        db.add(
            mission_event(
                mission,
                event_type="mission.task_invalidated",
                actor_type="system",
                actor_id="",
                reason=reason,
                payload={"task_key": key, "invalidated": True},
            )
        )
    return invalidated


async def tick_mission(db, mission: Mission, owner: str | None = None) -> dict[str, Any]:
    """One durable orchestration pass. Safe to call from any worker."""
    owner = owner or uuid.uuid4().hex
    claimed = await claim_mission_lease(db, mission.id, owner)
    if not claimed:
        return {"skipped": "lease_held", "mission_id": mission.id}
    try:
        await db.refresh(mission)
        orchestrator = MissionOrchestrator(db, mission)
        evaluated = await orchestrator.evaluate()
        await db.commit()
        if not evaluated.get("ok"):
            return {"mission_id": mission.id, **evaluated}

        await orchestrator.collect()
        await db.commit()
        outcome = await orchestrator.evaluate_outcome()
        await db.commit()
        if mission.state in MISSION_TERMINAL_STATES or mission.state == "blocked":
            return {"mission_id": mission.id, **outcome}

        allowed, reason = orchestrator.authorize()
        if not allowed:
            return {"mission_id": mission.id, "skipped": reason}
        if mission.state == "waiting":
            await awalk_mission_to(
                mission, "executing", reason="mission tick resuming work", db=db
            )
        dispatched = await orchestrator.dispatch()
        tasks = await load_mission_tasks(db, mission.id)
        if dispatched or any(t.status in {"dispatched", "running"} for t in tasks):
            try:
                await awalk_mission_to(
                    mission, "waiting", reason="waiting for dispatched tasks", db=db
                )
            except ValueError:
                pass
        await db.commit()
        return {
            "mission_id": mission.id,
            "state": mission.state,
            "dispatched": dispatched,
        }
    finally:
        try:
            await db.rollback()
        except Exception:
            pass
        await release_mission_lease(db, mission.id, owner)


async def mission_tick(db, limit: int = 25, owner: str | None = None) -> dict[str, Any]:
    """Claim and tick every active mission, oldest/highest-priority first."""
    rows = (
        await db.execute(
            select(Mission)
            .where(Mission.state.in_(ACTIVE_MISSION_STATES))
            .order_by(Mission.priority, Mission.created_at)
            .limit(max(1, min(limit, 200)))
        )
    ).scalars().all()
    summary = {"checked": len(rows), "ticked": 0, "skipped": 0, "errors": 0}
    for mission in rows:
        try:
            result = await tick_mission(db, mission, owner=owner)
            if result.get("skipped"):
                summary["skipped"] += 1
            else:
                summary["ticked"] += 1
        except Exception:
            summary["errors"] += 1
            logger.exception("mission tick failed for %s", mission.id)
            try:
                await db.rollback()
            except Exception:
                pass
    return summary


# --- Bounded replanning (3.8) -------------------------------------------------


def _plan_scope(tasks: list[MissionTaskSpec]) -> dict[str, Any]:
    return {
        "keys": {t.key for t in tasks},
        "effects": {(t.adapter, t.action) for t in tasks if t.adapter or t.action},
        "tools": {tool for t in tasks for tool in t.required_tools},
    }


async def bounded_replan(
    db,
    mission: Mission,
    tasks: list[MissionTaskSpec],
    *,
    actor_id: str,
    requested_budget: float | None = None,
    actor_type: str = "agent",
) -> dict[str, Any]:
    """Accept a replan only when scope, budget and approvals do not grow.

    A growing plan is parked as a `PendingAction` for a human. The mission is
    not replanned until that request is decided; this same scaffold is what the
    Batch 4 approval store will replace.
    """
    current = await load_mission_tasks(db, mission.id)
    old_specs = [
        MissionTaskSpec(
            key=t.task_key,
            kind=t.kind,
            name=t.title or t.task_key,
            agent=t.agent,
            instruction=t.instruction,
            expected_deliverable=t.expected_deliverable,
            adapter=t.adapter,
            action=t.action,
            payload=dict(t.payload or {}),
            depends_on=list(t.depends_on or []),
            required_tools=list(t.required_tools or []),
        )
        for t in current
    ]
    old_scope = _plan_scope(old_specs)
    new_scope = _plan_scope(tasks)
    budget_grew = requested_budget is not None and (
        mission.budget is None or requested_budget > float(mission.budget)
    )
    scope_grew = bool(
        new_scope["keys"] - old_scope["keys"]
        or new_scope["effects"] - old_scope["effects"]
        or new_scope["tools"] - old_scope["tools"]
    )

    if not budget_grew and not scope_grew:
        rows = await replan_mission(
            db, mission, tasks, actor_id=actor_id, actor_type=actor_type,
            reason="bounded replan within approved scope",
        )
        return {"ok": True, "requires_approval": False, "tasks": len(rows)}

    approval = PendingAction(
        org_id=mission.org_id,
        agent_id=mission.owner_id if mission.owner_type == "agent" else None,
        tool_name="mission.replan",
        tool_args={
            "mission_id": mission.id,
            "requested_budget": requested_budget,
            "tasks": [t.model_dump(mode="json") for t in tasks],
            "scope_growth": {
                "keys": sorted(new_scope["keys"] - old_scope["keys"]),
                "effects": sorted(
                    [list(e) for e in new_scope["effects"] - old_scope["effects"]]
                ),
                "tools": sorted(new_scope["tools"] - old_scope["tools"]),
            },
        },
        context_summary=(
            f"Mission {mission.id} replan increases "
            f"{'budget ' if budget_grew else ''}{'scope' if scope_grew else ''}".strip()
        ),
        status="pending",
    )
    db.add(approval)
    db.add(
        mission_event(
            mission,
            event_type="mission.replan_approval_requested",
            actor_type=actor_type,
            actor_id=actor_id,
            payload={"approval_id": approval.id, "budget_grew": budget_grew},
        )
    )
    await db.flush()
    return {
        "ok": False,
        "requires_approval": True,
        "approval_id": approval.id,
        "budget_grew": budget_grew,
        "scope_grew": scope_grew,
    }


async def plan_new_mission(
    db, spec: MissionSpec, actor_id: str, *, org_id: str | None = None
) -> Mission:
    """Create an empty mission, then apply the deterministic goal plan."""
    if spec.tasks:
        return await create_mission(db, spec, actor_id, org_id=org_id)
    mission = await create_mission(db, spec, actor_id, org_id=org_id)
    if mission.goal_id:
        await MissionOrchestrator(db, mission).plan(actor_id)
    return mission
