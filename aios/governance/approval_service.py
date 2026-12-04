"""Canonical approval service — single human-approval contract (B4).

`pending_actions` is the canonical approval_requests store. This service is the
governance-facing facade: it stamps the B4 approval contract fields (mission,
task, action type, operation, context, risk, action fingerprint, requested
permissions, budget impact, expiry, authority, decision, evidence) when an
approval is requested, and records the human decision + evidence.

Execution-side verification (re-verify exact operation, reject mismatch, expire)
stays in `aios.core.approval_evidence` — this module never second-guesses it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from aios.core.action_policy import ActionClass, classify_tool_action
from aios.core.approval_evidence import approval_fingerprint
from aios.core.kpi_instrumentation import record_approval_latency

# Default human-approval window. Canonical approvals always carry an expiry so
# an unattended replay after the window cannot authorize a side effect.
DEFAULT_APPROVAL_TTL_SECONDS = 24 * 3600

_TERMINAL_STATUSES = frozenset({"consumed", "expired", "rejected"})


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _as_naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    exp = value
    if exp.tzinfo is not None:
        exp = exp.astimezone(timezone.utc).replace(tzinfo=None)
    return exp


def assess_action(*, tool_name: str, args: Any = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Port the central HITL category mapping into the approval contract.

    Delegates risk/approval classification to the central action policy
    (`aios.core.action_policy`, reached via the `business_hitl_policy` category
    mapping). Unknown side-effecting tools fail closed. Returns the
    approval-relevant assessment stamped onto the canonical approval row.
    """
    decision = classify_tool_action(str(tool_name or ""), args, context=context)
    if decision.action_class in {ActionClass.READ_INTERNAL, ActionClass.REVERSIBLE_INTERNAL}:
        risk = "low"
    elif decision.action_class in {ActionClass.ROUTINE_SIDE_EFFECT, ActionClass.UNKNOWN_SIDE_EFFECT}:
        risk = "medium"
    else:
        risk = "high"
    return {
        "tool_name": decision.tool_name,
        "action_class": decision.action_class.value,
        "requires_approval": bool(decision.requires_approval),
        "risk": risk,
        "reason": decision.reason,
        "fail_closed": bool(decision.fail_closed),
    }


async def create_approval_request(
    db: Any,
    *,
    org_id: str,
    mission_id: str = "",
    task_id: str = "",
    agent_id: str = "",
    conversation_id: str = "",
    requester_user_id: str = "",
    tool_name: str = "",
    action: str = "",
    args: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    requested_permissions: list[str] | None = None,
    budget_impact: float | None = None,
    authority: str = "",
    risk: str = "",
    action_fingerprint: str | None = None,
    expires_at: datetime | None = None,
    ttl_seconds: int | None = None,
) -> Any:
    """Create a canonical approval request row. Fail-closed defaults."""
    from aios.db.models import PendingAction

    operation = str(action or tool_name or "").strip()
    operation_args = dict(args or {})
    fingerprint = str(action_fingerprint or "") or approval_fingerprint(operation_args)
    assessment = assess_action(tool_name=operation, args=operation_args, context=context)
    if not risk:
        risk = str(assessment.get("risk") or "high")

    effective_expiry = _as_naive_utc(expires_at)
    if effective_expiry is None and ttl_seconds is not None:
        effective_expiry = _as_naive_utc(_now() + timedelta(seconds=int(ttl_seconds)))
    if effective_expiry is None:
        effective_expiry = _as_naive_utc(_now() + timedelta(seconds=DEFAULT_APPROVAL_TTL_SECONDS))

    row = PendingAction(
        id=str(uuid.uuid4()),
        org_id=str(org_id or ""),
        agent_id=str(agent_id or "") or None,
        conversation_id=str(conversation_id or "") or None,
        tool_name=operation,
        tool_args=operation_args,
        context_summary=f"approval: {operation}",
        status="pending",
        mission_id=str(mission_id or "") or None,
        task_id=str(task_id or "") or None,
        action_type="tool_call",
        operation=operation,
        context=dict(context or {}),
        risk=str(risk),
        action_fingerprint=fingerprint,
        requested_permissions=list(requested_permissions or []),
        budget_impact=float(budget_impact or 0),
        expires_at=effective_expiry,
        authority=str(authority or ""),
        decision="pending",
        requester=str(requester_user_id or "") or None,
        evidence={
            "event": "approval.requested",
            "tool_name": operation,
            "action_fingerprint": fingerprint,
            "risk": str(risk),
            "requires_approval": bool(assessment.get("requires_approval")),
            "action_class": str(assessment.get("action_class") or ""),
        },
    )
    db.add(row)
    try:
        await db.commit()
        await db.refresh(row)
    except Exception:
        await db.rollback()
        raise
    return row


async def decide_approval(
    db: Any,
    *,
    action_id: str,
    org_id: str,
    decision: str,
    decided_by: str = "",
    authority: str = "",
    evidence: dict[str, Any] | None = None,
) -> Any:
    """Record a human decision on a canonical approval request. Fail-closed."""
    from aios.db.models import PendingAction

    row = (
        await db.execute(
            select(PendingAction).where(PendingAction.id == action_id, PendingAction.org_id == str(org_id or ""))
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    status = str(decision or "").strip().lower()
    if status not in {"approved", "rejected"}:
        return row
    if str(getattr(row, "status", "") or "") in _TERMINAL_STATUSES:
        return row
    row.status = status
    row.decision = status
    row.decided_by = str(decided_by or "") or None
    from datetime import datetime, timezone

    row.decided_at = datetime.now(timezone.utc).replace(tzinfo=None)
    row.authority = str(authority or "") or None
    record_approval_latency(
        approval_id=str(row.id),
        created_at=row.created_at,
        decided_at=row.decided_at,
    )
    ev = dict(getattr(row, "evidence", None) or {})
    ev.update(
        {
            "event": f"approval.{status}",
            "decided_by": str(decided_by or ""),
            "decided_at": row.decided_at.isoformat() if row.decided_at else None,
            "authority": str(authority or ""),
        }
    )
    if evidence:
        ev.update(evidence)
    row.evidence = ev
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return row


async def get_approval(db: Any, *, action_id: str, org_id: str) -> Any:
    from aios.db.models import PendingAction

    return (
        await db.execute(
            select(PendingAction).where(PendingAction.id == action_id, PendingAction.org_id == str(org_id or ""))
        )
    ).scalar_one_or_none()


__all__ = [
    "DEFAULT_APPROVAL_TTL_SECONDS",
    "assess_action",
    "create_approval_request",
    "decide_approval",
    "get_approval",
]
