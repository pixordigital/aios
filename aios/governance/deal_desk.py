"""Deal Desk Governado — wedge B2B. Audit-only discount flagging.

Discount above the plan ceiling no longer blocks or creates approval rows:
the change executes and the deviation is recorded (AuditLog + CrmDealVersion)
so a manager can review it after the fact. Blocking lives only in the
runtime HITL gate (close / value ceiling), not here.
"""

from aios.db.models import AuditLog, CrmDealVersion


def _max_discount_for_plan(plan: str) -> float:
    # map plan → max discount %; PLANS holds quotas/channels, not discounts
    return {"free": 5, "starter": 5, "pro": 12, "enterprise": 18, "unlimited": 100}.get(plan, 5)


def _exposure(value: float, discount: float, max_discount: float) -> float:
    if discount <= max_discount:
        return 0.0
    return round(value * (discount - max_discount) / 100, 2)


def _plan_of(org) -> str:
    return (org.extra_data or {}).get("plan", "free") if org else "free"


def discount_flag_for(org, old_value: float, new_value: float, discount_pct: float | None = None) -> dict | None:
    """Pure: deviation dict when the implied discount exceeds the plan ceiling."""
    plan = _plan_of(org)
    max_disc = _max_discount_for_plan(plan)
    discount = 0.0
    if old_value and new_value and new_value < old_value:
        discount = (old_value - new_value) / old_value * 100
    if discount_pct is not None:
        try:
            discount = max(discount, float(discount_pct))
        except (TypeError, ValueError):
            pass
    if discount <= max_disc:
        return None
    base = float(old_value or new_value or 0)
    return {
        "discount": round(discount, 1),
        "max_discount": max_disc,
        "exposure": _exposure(base, discount, max_disc),
        "plan": plan,
    }


async def audit_deal_change(deal, new_value: float, new_extra: dict | None, org, db, changed_by: str = "agent", agent_id: str | None = None, changed_by_type: str = "agent"):
    """Record a value/discount change. Alert-only: never blocks, no PendingAction.

    Returns (allowed, pending, exposure) kept for caller compatibility;
    allowed is now always True.
    """
    _ = agent_id  # kept in signature for legacy callers
    flag = discount_flag_for(org, float(deal.value or 0), float(new_value or 0), (new_extra or {}).get("discount_pct"))
    exposure = flag["exposure"] if flag else 0.0
    try:
        db.add(AuditLog(org_id=deal.org_id, user_id=changed_by, action="deal_audit", resource_type="crm_deal", resource_id=deal.id, details=flag or {"discount": 0.0, "max_discount": _max_discount_for_plan(_plan_of(org)), "exposure": 0.0, "plan": _plan_of(org)}))
    except Exception:
        pass
    try:
        if new_value != deal.value:
            db.add(CrmDealVersion(deal_id=deal.id, org_id=deal.org_id, changed_by=changed_by, changed_by_type=changed_by_type, field="value", old_value=str(deal.value), new_value=str(new_value), extra_data=flag or {}))
    except Exception:
        pass
    return True, None, exposure
