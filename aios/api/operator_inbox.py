"""Read-only human operator inbox — coordinator's aggregated read model."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from aios.api.deps import get_current_user, get_org_id
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import DeadLetter, OwnerNotification, PendingAction
from aios.governance.ocp import DecisionRecord, SharedTask

router = APIRouter(prefix="/api/operator-inbox", tags=["operator-inbox"])

_BODY_CHARS = 300


def _iso(value):
    return value.isoformat() if value else None


def _escalation(r) -> bool:
    """Pending side-effect actions at medium+ risk are escalated to the human."""
    risk = str(getattr(r, "risk", "") or "").strip().lower()
    return risk in {"medium", "high"}


async def build_operator_inbox(db: DatabaseBackend, org_id: str, limit: int) -> dict:
    """Org-scoped reads only. No writes, no side effects, no job enqueue."""
    pending_rows = (
        await db.execute(
            select(PendingAction)
            .where(PendingAction.org_id == org_id, PendingAction.status == "pending")
            .order_by(PendingAction.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    pending_actions = [
        {
            "id": r.id,
            "agent_id": r.agent_id,
            "tool_name": r.tool_name,
            "context_summary": r.context_summary,
            "risk": str(r.risk or ""),
            "budget_impact": float(r.budget_impact or 0),
            "action_fingerprint": str(r.action_fingerprint or ""),
            "escalation": _escalation(r),
            "created_at": _iso(r.created_at),
            "actions": {
                "approve": f"/api/operator-inbox/approvals/{r.id}/approve",
                "reject": f"/api/operator-inbox/approvals/{r.id}/reject",
            },
        }
        for r in pending_rows
    ]

    blocked_rows = (
        await db.execute(
            select(SharedTask)
            .where(SharedTask.org_id == org_id, SharedTask.status == "blocked")
            .order_by(SharedTask.updated_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    blocked_tasks = [
        {
            "id": r.id,
            "title": r.title,
            "objective": r.objective,
            "owner_id": r.owner_id,
            "updated_at": _iso(r.updated_at),
        }
        for r in blocked_rows
    ]

    notification_rows = (
        await db.execute(
            select(OwnerNotification)
            .where(OwnerNotification.org_id == org_id, OwnerNotification.acked_at.is_(None))
            .order_by(OwnerNotification.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    owner_notifications = [
        {
            "id": r.id,
            "urgency": r.urgency,
            "body": (r.body or "")[:_BODY_CHARS],
            "created_at": _iso(r.created_at),
            "deadline_at": _iso(r.deadline_at),
        }
        for r in notification_rows
    ]

    dead_rows = (
        await db.execute(
            select(DeadLetter)
            .where(DeadLetter.org_id == org_id)
            .order_by(DeadLetter.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    dead_letters = [
        {
            "id": r.id,
            "job_name": r.job_name,
            # status is stored verbatim; no derived "resolved" flag exists.
            "status": r.status,
            "error": (r.error or "")[:_BODY_CHARS],
            "created_at": _iso(r.created_at),
        }
        for r in dead_rows
    ]

    decision_rows = (
        await db.execute(
            select(DecisionRecord)
            .where(
                DecisionRecord.org_id == org_id,
                DecisionRecord.status.in_(("proposed", "under_review")),
            )
            .order_by(DecisionRecord.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    decisions = [
        {
            "id": r.id,
            "title": r.title,
            "change_type": r.change_type,
            "status": r.status,
            "level": r.level,
            "created_at": _iso(r.created_at),
        }
        for r in decision_rows
    ]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "pending_actions": len(pending_actions),
            "blocked_tasks": len(blocked_tasks),
            "owner_notifications": len(owner_notifications),
            "dead_letters": len(dead_letters),
            "decisions": len(decisions),
        },
        "pending_actions": pending_actions,
        "blocked_tasks": blocked_tasks,
        "owner_notifications": owner_notifications,
        "dead_letters": dead_letters,
        "decisions": decisions,
    }


@router.get("")
async def operator_inbox(
    limit: int = Query(20, ge=1, le=100),
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    return await build_operator_inbox(db, org_id, limit)


@router.post("/approvals/{action_id}/approve")
async def operator_approve_action(
    action_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    user=Depends(get_current_user),
):
    from aios.api.approvals import approve_action

    return await approve_action(action_id, db=db, user=user)


@router.post("/approvals/{action_id}/reject")
async def operator_reject_action(
    action_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    user=Depends(get_current_user),
):
    from aios.api.approvals import reject_action

    return await reject_action(action_id, db=db, user=user)
