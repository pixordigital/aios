# Autonomy Policy Management

> 20 nodes · cohesion 0.16

## Key Concepts

- **evaluate_autonomy()** (15 connections) — `aios/governance/autonomy.py`
- **test_autonomy.py** (14 connections) — `tests/test_autonomy.py`
- **normalize_autonomy_level()** (8 connections) — `aios/governance/autonomy.py`
- **risk_for_action_class()** (7 connections) — `aios/governance/autonomy.py`
- **autonomy.py** (7 connections) — `aios/governance/autonomy.py`
- **test_level_four_escalates_high_risk_above_founder_authority()** (2 connections) — `tests/test_autonomy.py`
- **test_level_one_allows_low_risk_autonomous_only()** (2 connections) — `tests/test_autonomy.py`
- **test_level_three_allows_low_plus_medium_within_cap()** (2 connections) — `tests/test_autonomy.py`
- **test_level_two_allows_medium_only_within_financial_cap()** (2 connections) — `tests/test_autonomy.py`
- **test_level_zero_allows_read_only_actions()** (2 connections) — `tests/test_autonomy.py`
- **test_level_zero_requires_human_approval_for_side_effects()** (2 connections) — `tests/test_autonomy.py`
- **test_medium_risk_needs_human_below_level_two_even_with_cap()** (2 connections) — `tests/test_autonomy.py`
- **test_missing_level_resolves_to_default_one()** (2 connections) — `tests/test_autonomy.py`
- **test_unknown_or_invalid_level_fails_closed_to_human_only()** (2 connections) — `tests/test_autonomy.py`
- **test_autonomy_levels_are_bounded_zero_to_four()** (1 connections) — `tests/test_autonomy.py`
- **Autonomy policy model 0-4 (B4.4) — deterministic execution-boundary evaluation.…** (1 connections) — `aios/governance/autonomy.py`
- **Missing (None) resolves to DEFAULT_AUTONOMY_LEVEL; invalid values fail closed…** (1 connections) — `aios/governance/autonomy.py`
- **Single ActionClass→risk mapping shared by runtime gate and engine.** (1 connections) — `aios/governance/autonomy.py`
- **Deterministic allow/require-approval decision for one action at one level.…** (1 connections) — `aios/governance/autonomy.py`
- **B4.4 — autonomy policy model 0-4 deterministic evaluation.** (1 connections) — `tests/test_autonomy.py`

## Relationships

- [Community 354](Community_354.md) (3 shared connections)
- [Community 47](Community_47.md) (3 shared connections)
- [Community 497](Community_497.md) (2 shared connections)
- [Community 438](Community_438.md) (2 shared connections)
- [Community 609](Community_609.md) (2 shared connections)
- [Community 48](Community_48.md) (1 shared connections)

## Source Files

- `aios/governance/autonomy.py`
- `tests/test_autonomy.py`

## Audit Trail

- EXTRACTED: 43 (98%)
- INFERRED: 1 (2%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*