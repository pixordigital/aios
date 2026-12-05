"""B4.4 — autonomy policy model 0-4 deterministic evaluation."""

from aios.governance.autonomy import (
    AUTONOMY_LEVELS,
    DEFAULT_AUTONOMY_LEVEL,
    ESCALATION_DECISION_LEVEL,
    evaluate_autonomy,
    normalize_autonomy_level,
)


def test_autonomy_levels_are_bounded_zero_to_four():
    assert AUTONOMY_LEVELS == (0, 1, 2, 3, 4)
    assert DEFAULT_AUTONOMY_LEVEL == 1


def test_missing_level_resolves_to_default_one():
    assert normalize_autonomy_level(None) == 1


def test_unknown_or_invalid_level_fails_closed_to_human_only():
    assert normalize_autonomy_level("bogus") == 0
    assert normalize_autonomy_level(-1) == 0
    assert normalize_autonomy_level(99) == 0


def test_level_zero_requires_human_approval_for_side_effects():
    v = evaluate_autonomy(level=0, risk="high", action_class="external_commitment")
    assert v["decision"] == "require_approval"
    assert v["escalated"] is False

    v = evaluate_autonomy(level=0, risk="medium", action_class="routine_side_effect")
    assert v["decision"] == "require_approval"


def test_level_zero_allows_read_only_actions():
    v = evaluate_autonomy(level=0, risk="low", action_class="read_internal")
    assert v["decision"] == "allow"


def test_level_one_allows_low_risk_autonomous_only():
    low = evaluate_autonomy(level=1, risk="low", action_class="crm_set_follow_up")
    assert low["decision"] == "allow"

    medium = evaluate_autonomy(level=1, risk="medium", action_class="routine_side_effect")
    assert medium["decision"] == "require_approval"

    high = evaluate_autonomy(level=1, risk="high", action_class="external_commitment")
    assert high["decision"] == "require_approval"


def test_level_two_allows_medium_only_within_financial_cap():
    ok = evaluate_autonomy(level=2, risk="medium", action_class="routine_side_effect", financial_limit_brl=1000.0, budget_impact_brl=100.0, spent_brl=50.0)
    assert ok["decision"] == "allow"

    over = evaluate_autonomy(level=2, risk="medium", action_class="routine_side_effect", financial_limit_brl=100.0, budget_impact_brl=100.0, spent_brl=50.0)
    assert over["decision"] == "require_approval"

    no_cap = evaluate_autonomy(level=2, risk="medium", action_class="routine_side_effect", financial_limit_brl=0.0)
    assert no_cap["decision"] == "require_approval"


def test_level_three_allows_low_plus_medium_within_cap():
    ok = evaluate_autonomy(level=3, risk="medium", action_class="routine_side_effect", financial_limit_brl=500.0, budget_impact_brl=10.0)
    assert ok["decision"] == "allow"

    high = evaluate_autonomy(level=3, risk="high", action_class="external_commitment", financial_limit_brl=5000.0)
    assert high["decision"] == "require_approval"


def test_level_four_escalates_high_risk_above_founder_authority():
    escalated = evaluate_autonomy(
        level=4, risk="high", action_class="external_commitment",
        financial_limit_brl=5000.0, decision_level=2,
    )
    assert escalated["decision"] == "require_approval"
    assert escalated["escalated"] is True
    assert "escalate" in escalated["reason"]

    founder_authority = evaluate_autonomy(
        level=4, risk="high", action_class="external_commitment",
        financial_limit_brl=5000.0, decision_level=ESCALATION_DECISION_LEVEL,
    )
    # Founder authority cleared level 4: high risk autonomous execution allowed.
    assert founder_authority["decision"] == "allow"
    assert founder_authority["escalated"] is False


def test_medium_risk_needs_human_below_level_two_even_with_cap():
    v = evaluate_autonomy(level=1, risk="medium", action_class="routine_side_effect", financial_limit_brl=10_000.0)
    assert v["decision"] == "require_approval"
