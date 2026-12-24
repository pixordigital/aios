"""Autonomy policy model 0-4 (B4.4) — deterministic execution-boundary evaluation.

Levels:
    0 — human-only: no autonomous execution, side effects require human approval.
    1 — autonomous for low-risk actions; medium+ require human approval.
    2 — low-risk autonomous; medium autonomous only within the configured financial cap.
    3 — low+medium autonomous within financial cap; high-risk requires human approval.
    4 — level 3 + high-risk actions escalate to Founder decision level.

Evaluation is pure and deterministic (no DB, no LLM). Financial cap is caller
provided; medium-risk autonomous execution fails closed when no positive cap is set.

Default autonomy level is 1: missing (None) resolves to DEFAULT_AUTONOMY_LEVEL.
Explicit invalid/unknown levels fail closed to 0 (human-only).
"""

from __future__ import annotations

from aios.core.action_policy import ActionClass

AUTONOMY_LEVELS = (0, 1, 2, 3, 4)
DEFAULT_AUTONOMY_LEVEL = 1
ESCALATION_DECISION_LEVEL = 3

_RISK_ORDER = {"low": 0, "medium": 1, "high": 2}

_SIDE_EFFECT_CLASSES = frozenset(
    {
        ActionClass.MONEY.value,
        ActionClass.EXTERNAL_COMMITMENT.value,
        ActionClass.PII_LEGAL.value,
        ActionClass.BULK_COMMS.value,
        ActionClass.DESTRUCTIVE.value,
        ActionClass.PROD_PUBLISH.value,
        ActionClass.ROUTINE_SIDE_EFFECT.value,
        ActionClass.UNKNOWN_SIDE_EFFECT.value,
    }
)


def normalize_autonomy_level(level: int | None) -> int:
    """Missing (None) resolves to DEFAULT_AUTONOMY_LEVEL; invalid values fail closed to 0."""
    if level is None:
        return DEFAULT_AUTONOMY_LEVEL
    try:
        lvl = int(level)
    except (TypeError, ValueError):
        return 0
    return lvl if lvl in AUTONOMY_LEVELS else 0


def risk_for_action_class(action_class: str) -> str:
    """Single ActionClass→risk mapping shared by runtime gate and engine."""
    cls = str(action_class or "")
    if cls in (ActionClass.READ_INTERNAL.value, ActionClass.REVERSIBLE_INTERNAL.value):
        return "low"
    if cls in (ActionClass.ROUTINE_SIDE_EFFECT.value, ActionClass.UNKNOWN_SIDE_EFFECT.value):
        return "medium"
    return "high"


def evaluate_autonomy(
    *,
    level: int | None,
    risk: str = "low",
    action_class: str = "",
    budget_impact_brl: float = 0.0,
    spent_brl: float = 0.0,
    financial_limit_brl: float = 0.0,
    decision_level: int | None = None,
) -> dict:
    """Deterministic allow/require-approval decision for one action at one level.

    Outcome vocabulary: "allow" (autonomous execution permitted), "require_approval"
    (human must approve/escalate before execution), never "deny" here (denial stays
    with the HITL/proof layer).
    """
    lvl = normalize_autonomy_level(level)
    risk_norm = str(risk or "low").strip().lower()
    rank = _RISK_ORDER.get(risk_norm, 0)
    is_side_effect = str(action_class or "") in _SIDE_EFFECT_CLASSES or rank > 0

    outcome = "allow"
    reason = "within autonomy level"
    escalated = False

    if not is_side_effect:
        outcome = "allow"
        reason = "read-only action"
    elif str(action_class or "") == ActionClass.UNKNOWN_SIDE_EFFECT.value:
        # Unknown integrations are explicitly fail-closed in action_policy.
        # A numeric autonomy grant or financial cap cannot make an unclassified
        # side effect safe; require a human decision for each call.
        outcome = "require_approval"
        reason = "unknown side effects always require human approval"
    elif lvl < 1:
        outcome = "require_approval"
        reason = "autonomy level 0 requires human approval"
    elif rank == 0:
        pass  # low-risk action within autonomy level
    elif rank == 1:
        limit = float(financial_limit_brl or 0)
        if lvl < 2 or limit <= 0 or (float(spent_brl or 0) + float(budget_impact_brl or 0)) > limit:
            outcome = "require_approval"
            reason = "medium action requires human approval or financial cap"
    else:
        # rank == 2 (high risk): autonomous only at level 4 within financial cap,
        # and only with authority at/above the Founder decision level.
        # Missing authority is not founder authorization. Callers must provide
        # explicit evidence that this action is being decided at that level.
        authority = int(decision_level) if decision_level is not None else 0
        limit = float(financial_limit_brl or 0)
        over_limit = limit <= 0 or (float(spent_brl or 0) + float(budget_impact_brl or 0)) > limit
        if over_limit:
            outcome = "require_approval"
            reason = "high risk action exceeds financial cap"
        elif lvl < 4:
            outcome = "require_approval"
            reason = f"high risk action requires human approval at autonomy level {lvl}"
        elif authority < ESCALATION_DECISION_LEVEL:
            escalated = True
            outcome = "require_approval"
            reason = f"escalate to founder decision level {ESCALATION_DECISION_LEVEL}"

    return {
        "decision": outcome,
        "reason": reason,
        "risk": risk_norm,
        "action_class": str(action_class or ""),
        "autonomy_level": lvl,
        "escalated": escalated,
        "financial_limit_brl": float(financial_limit_brl or 0),
    }


__all__ = [
    "AUTONOMY_LEVELS",
    "DEFAULT_AUTONOMY_LEVEL",
    "ESCALATION_DECISION_LEVEL",
    "evaluate_autonomy",
    "normalize_autonomy_level",
    "risk_for_action_class",
]
