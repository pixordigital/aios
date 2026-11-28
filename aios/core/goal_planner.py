"""Deterministic, read-only goal -> business run plan.

No writes, no network, no invented departments, agents, metrics or adapters.
A business step exists only when the caller passes one explicitly approved
side-effect descriptor.
"""

from __future__ import annotations

from sqlalchemy import select

from aios.core.business_run import BusinessRunSpec, BusinessStep
from aios.db.models import Agent, Organization, User
from aios.governance.ocp import Department, DepartmentMember, OrgGoal

# Priority is explicit; unknown slugs sort after it, then by slug/id.
_DEPT_PRIORITY = (
    "sales", "commercial", "operations", "cs", "finance", "executive-secretary"
)
_ESCALATION = (
    "Escalate out-of-scope work to notify_human; "
    "never send/pay/publish externally without approval."
)


def _metric(value: float | None) -> str:
    return "not set" if value is None else f"{value:g}"


async def _departments(db, org_id: str, limit: int) -> list[Department]:
    rows = (
        await db.execute(
            select(Department).where(
                Department.org_id == org_id, Department.is_active.is_(True)
            )
        )
    ).scalars().all()
    order = {slug: i for i, slug in enumerate(_DEPT_PRIORITY)}
    rows = sorted(
        rows,
        key=lambda d: (order.get((d.slug or "").strip().lower(), len(order)),
                       (d.slug or "").strip().lower(), d.id),
    )
    return rows[:limit]


async def _agents_by_department(db, org_id: str, dept_ids: list[str]) -> dict[str, Agent]:
    if not dept_ids:
        return {}
    rows = (
        await db.execute(
            select(DepartmentMember, Agent)
            .join(Agent, Agent.id == DepartmentMember.agent_id)
            .where(
                DepartmentMember.org_id == org_id,
                DepartmentMember.member_type == "agent",
                DepartmentMember.is_active.is_(True),
                DepartmentMember.department_id.in_(dept_ids),
                Agent.org_id == org_id,
                Agent.status == "active",
            )
            .order_by(Agent.name, Agent.id)
        )
    ).all()
    chosen: dict[str, Agent] = {}
    for member, agent in rows:
        chosen.setdefault(member.department_id, agent)
    return chosen


def _instruction(goal: OrgGoal, dept: Department) -> str:
    description = (goal.description or "").strip() or "No description provided."
    return (
        f"Goal: {goal.title}\n"
        f"Department: {dept.name} ({dept.slug})\n"
        f"Description: {description}\n"
        f"Metric: {(goal.metric_name or 'not set').strip()}; "
        f"target: {_metric(goal.target)}; current: {_metric(goal.current)}\n"
        f"Deliverable: a written result with evidence tied to the metric above.\n"
        f"{_ESCALATION}"
    )


async def plan_from_goal(
    db,
    goal_id: str,
    actor_id: str,
    *,
    max_steps: int = 6,
    safe_business_action: dict | None = None,
) -> BusinessRunSpec:
    """Plan a run from real OCP rows. Actor must belong to the goal's org."""
    if max_steps < 1:
        raise ValueError("max_steps must be >= 1")

    goal = await db.get(OrgGoal, goal_id)
    if goal is None:
        raise ValueError("goal not found")
    if goal.status != "active":
        raise ValueError("goal is not active")

    org = await db.get(Organization, goal.org_id)
    if org is None:
        raise ValueError("goal organization not found")
    actor = await db.get(User, actor_id)
    if actor is None or str(actor.org_id) != str(goal.org_id):
        raise ValueError("actor cannot plan a goal from another organization")

    business_step = None
    if safe_business_action is not None:
        if not isinstance(safe_business_action, dict):
            raise ValueError("safe_business_action must be a dict")
        adapter = str(safe_business_action.get("adapter") or "").strip()
        action = str(safe_business_action.get("action") or "").strip()
        payload = safe_business_action.get("payload") or {}
        if not adapter or not action:
            raise ValueError("safe_business_action requires adapter and action")
        if not isinstance(payload, dict):
            raise ValueError("safe_business_action payload must be a dict")
        business_step = BusinessStep(
            kind="business",
            name=f"Record: {action}",
            adapter=adapter,
            action=action,
            payload=dict(payload),
            instruction=f"Only the explicitly approved {adapter}/{action} call. {_ESCALATION}",
            expected_deliverable="Adapter receipt in the run record.",
        )

    dept_limit = min(3, max_steps - (1 if business_step else 0))
    depts = await _departments(db, goal.org_id, dept_limit)
    agents = await _agents_by_department(db, goal.org_id, [d.id for d in depts])
    steps: list[BusinessStep] = []
    for dept in depts:
        agent = agents.get(dept.id)
        steps.append(
            BusinessStep(
                kind="agent",
                name=f"{dept.name}: {goal.title}",
                agent=agent.name if agent else None,
                department=dept.slug,
                instruction=_instruction(goal, dept),
                expected_deliverable=f"Evidence of progress on {goal.metric_name or 'the goal metric'}.",
            )
        )
    if business_step is not None:
        steps.append(business_step)

    return BusinessRunSpec(
        org_slug=org.slug,
        title=f"Run: {goal.title}",
        goal_id=goal.id,
        version="1",
        steps=steps,
    )
