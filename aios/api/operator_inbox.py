"""Read-only human operator inbox — coordinator's aggregated read model."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from aios.api.deps import get_current_user, get_org_id
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import DeadLetter, Organization, OwnerNotification, PendingAction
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
            .where(
                DeadLetter.org_id == org_id,
                DeadLetter.status.not_in(("retried", "resolved")),
            )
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


_DIGEST_LABELS = {
    "en": ("APPROVAL", "BLOCKED", "NOTIFY", "DECISION", "FAILED"),
    "pt": ("APROVAÇÃO", "BLOQUEADO", "AVISO", "DECISÃO", "FALHA"),
    "es": ("APROBACIÓN", "BLOQUEADO", "AVISO", "DECISIÓN", "FALLO"),
}
_DIGEST_SUMMARY = {
    "en": "{a} approvals pending, {b} blocked, {n} notifications, {d} decisions, {f} failed",
    "pt": "{a} aprovações pendentes, {b} bloqueadas, {n} notificações, {d} decisões, {f} falhas",
    "es": "{a} aprobaciones pendientes, {b} bloqueadas, {n} notificaciones, {d} decisiones, {f} fallos",
}
_DIGEST_HEADERS = {"en": "aios owner digest", "pt": "aios resumo do dono", "es": "aios resumen del dueño"}


def build_owner_digest(inbox: dict, *, max_items: int = 5, locale: str = "en") -> dict:
    """One exception-oriented digest instead of per-event pings. Pure; no writes.

    Human attention focuses on what needs a decision: pending approvals,
    blocked work, escalated notifications, proposed decisions, failures.
    """
    pending = list(inbox.get("pending_actions") or [])
    blocked = list(inbox.get("blocked_tasks") or [])
    notifications = list(inbox.get("owner_notifications") or [])
    dead = list(inbox.get("dead_letters") or [])
    decisions = list(inbox.get("decisions") or [])

    counts = {
        "pending_actions": len(pending),
        "blocked_tasks": len(blocked),
        "owner_notifications": len(notifications),
        "dead_letters": len(dead),
        "decisions": len(decisions),
    }

    loc = locale if locale in _DIGEST_LABELS else "en"
    lbl_approval, lbl_blocked, lbl_notify, lbl_decision, lbl_failed = _DIGEST_LABELS[loc]
    highlights: list[str] = []
    for p in pending[:max_items]:
        risk = p.get("risk") or "unrated"
        summary = (p.get("context_summary") or "").replace("\n", " ")[:120]
        highlights.append(f"{lbl_approval} [{risk}] {p.get('tool_name','?')}: {summary}")
    for b in blocked[:max_items]:
        highlights.append(f"{lbl_blocked} {b.get('title','?')}")
    for n in notifications[:max_items]:
        highlights.append(f"{lbl_notify} [{n.get('urgency','?')}] {(n.get('body') or '')[:120]}")
    for d in decisions[:max_items]:
        highlights.append(f"{lbl_decision} {d.get('title','?')} ({d.get('status','?')})")
    for x in dead[:max_items]:
        highlights.append(f"{lbl_failed} {x.get('job_name','?')}")

    summary = _DIGEST_SUMMARY[loc].format(
        a=counts['pending_actions'], b=counts['blocked_tasks'], n=counts['owner_notifications'],
        d=counts['decisions'], f=counts['dead_letters'],
    )
    return {"summary": summary, "counts": counts, "highlights": highlights, "locale": loc}


def render_digest_text(digest: dict) -> str:
    header = _DIGEST_HEADERS.get(digest.get("locale") or "en", _DIGEST_HEADERS["en"])
    lines = [header, digest.get("summary", "")]
    lines += [f"- {h}" for h in (digest.get("highlights") or [])]
    return "\n".join(line for line in lines if line)


def _digest_due(extra_data, today: str) -> bool:
    """Persisted once-per-day guard (BRT day stamp on the org row).

    The old in-process daily guards reset whenever a different worker
    process won the cron lock, so the digest re-posted every few minutes.
    The stamp lives in the DB: exactly one delivery per org per BRT day,
    whichever tick (morning/escalation) gets there first.
    """
    return (extra_data or {}).get("owner_digest_day") != today


async def send_owner_digest(org_id: str, *, limit: int = 20, urgency: str = "info") -> dict:
    """Build org digest and deliver to owner. Skip when nothing needs attention
    or when today's digest already went out (see `_digest_due`)."""
    from zoneinfo import ZoneInfo

    from aios.core.owner_notify import deliver_owner
    from aios.db.engine import async_session

    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
    async with async_session() as db:
        org = await db.get(Organization, org_id)
        if org is not None and not _digest_due(org.extra_data, today):
            return {"sent": False, "reason": "digest already sent today"}
        inbox = await build_operator_inbox(db, org_id, limit)
        from aios.core.org_settings import resolve_locale

        digest = build_owner_digest(inbox, locale=await resolve_locale(org_id, None, db))
        if not any(digest["counts"].values()):
            return {"sent": False, "reason": "nothing pending", "digest": digest}
        if org is not None:
            org.extra_data = {**(org.extra_data or {}), "owner_digest_day": today}
            await db.commit()
    delivery = await deliver_owner(org_id, render_digest_text(digest), urgency=urgency)
    return {"sent": bool(delivery.get("ok")), "digest": digest, "delivery": delivery}


@router.get("/digest")
async def operator_digest(
    limit: int = Query(20, ge=1, le=100),
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    """Owner digest: exceptions + decisions, not per-step babysitting."""
    inbox = await build_operator_inbox(db, org_id, limit)
    return build_owner_digest(inbox)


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
