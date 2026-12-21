"""Home inbox + usage rings data shaped for the dashboard (OpenBot P0 round 2).

Pure helpers over data the dashboard already loads (monthly usage dict,
CRM work queue, non-terminal missions), so the grouping rules are unit
testable without a request cycle. Proactivity pause lives in
``Organization.extra_data[PROACTIVITY_PAUSED_KEY]`` and gates the daily
CRM stall publisher in ``cron_scheduler``.
"""

PROACTIVITY_PAUSED_KEY = "proactivity_paused"

_FX_BRL_PER_USD = 5.5  # same FX the dashboard KPI cost uses


def proactivity_paused(org_extra: dict | None) -> bool:
    return bool((org_extra or {}).get(PROACTIVITY_PAUSED_KEY))


def _fmt_int(n: float) -> str:
    return f"{int(round(float(n))):,}".replace(",", ".")


def _ring(key: str, label: str, used: float, limit: float | None, *, unlimited_at: float) -> dict | None:
    # PLANS "unlimited" sentinels differ per dimension (msgs/cost 999999,
    # tokens 999999999) — only the exact sentinel means unlimited; legit
    # enterprise limits (500M tokens) must still render.
    if limit is None or float(limit) <= 0 or float(limit) >= unlimited_at:
        return None
    pct = round(min(100.0, max(0.0, float(used) / float(limit) * 100)), 1)
    return {
        "key": key,
        "label": label,
        "used": used,
        "limit": limit,
        "pct": pct,
        "used_display": _fmt_int(used),
        "limit_display": _fmt_int(limit),
    }


def usage_rings(usage_monthly: dict | None, *, today_iso: str, plan_limits: dict | None) -> list[dict]:
    """% of plan consumed: messages today, tokens this month, cost this month (BRL).

    Limits come from ``PLANS`` for the org's plan — the same source the run
    gate enforces — so the rings never promise more than the code allows.
    Unlimited/absent limits are omitted rather than shown as fake 0%.
    """
    if not isinstance(usage_monthly, dict) or not plan_limits:
        return []
    rings: list[dict] = []
    today_messages = 0
    for row in usage_monthly.get("daily_series") or []:
        if isinstance(row, dict) and row.get("date") == today_iso:
            today_messages = int(row.get("messages") or 0)
            break
    r = _ring("messages", "Mensagens hoje", today_messages, plan_limits.get("max_messages_per_day"),
              unlimited_at=999999)
    if r:
        rings.append(r)
    r = _ring("tokens", "Tokens no mês", float(usage_monthly.get("total_tokens") or 0),
              plan_limits.get("max_tokens_per_month"), unlimited_at=999999999)
    if r:
        rings.append(r)
    cost_brl = float(usage_monthly.get("total_cost_all") or 0.0) * _FX_BRL_PER_USD
    max_cost = plan_limits.get("max_cost_brl")
    r = _ring("cost", "Custo no mês (R$)", round(cost_brl, 2),
              float(max_cost) if isinstance(max_cost, (int, float)) else None,
              unlimited_at=999999)
    if r:
        r["used_display"] = f"R$ {_fmt_int(cost_brl)}"
        r["limit_display"] = f"R$ {_fmt_int(float(max_cost))}"
        rings.append(r)
    return rings


def followups_from_work_queue(rows: list[dict] | None, *, limit: int = 5) -> tuple[list[dict], int]:
    """Due follow-ups (``follow_up_due`` set by crm_service.work_queue), worst first."""
    due = [r for r in (rows or []) if r.get("follow_up_due")]
    due.sort(key=lambda r: (r.get("days_overdue") is None, -(r.get("days_overdue") or 0)))
    items = [
        {
            "deal_id": r.get("deal_id", ""),
            "lead_name": r.get("lead_name") or "—",
            "stage": r.get("stage") or "",
            "days_overdue": r.get("days_overdue"),
            "note": (r.get("note") or "")[:160],
            "value": r.get("value") or 0,
        }
        for r in due[:limit]
    ]
    return items, len(due)


def mission_items(missions: list | None, *, limit: int = 5) -> list[dict]:
    """Non-terminal missions for the Working group (title falls back to objective)."""
    out = []
    for m in missions or []:
        title = (getattr(m, "title", "") or getattr(m, "objective", "") or "")[:120]
        out.append({"id": getattr(m, "id", ""), "title": title or "—",
                    "state": getattr(m, "state", "") or ""})
    return out[:limit]
