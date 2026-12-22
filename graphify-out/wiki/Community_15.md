# Community 15

> 34 nodes · cohesion 0.11

## Key Concepts

- **test_model_intelligence.py** (30 connections) — `tests/test_model_intelligence.py`
- **model_runtime_eligible()** (15 connections) — `aios/core/router.py`
- **LLMError** (12 connections) — `aios/core/providers.py`
- **enforce_model_runtime_policy()** (11 connections) — `aios/core/providers.py`
- **_m()** (11 connections) — `tests/test_model_intelligence.py`
- **select_model()** (10 connections) — `aios/governance/model_intelligence.py`
- **eligible_models()** (9 connections) — `aios/governance/model_intelligence.py`
- **recommend_change()** (9 connections) — `aios/governance/model_intelligence.py`
- **cost_per_successful_task()** (7 connections) — `aios/governance/model_intelligence.py`
- **_org_model_policy()** (6 connections) — `aios/core/router.py`
- **_registry_allows_model()** (5 connections) — `aios/core/router.py`
- **test_enforce_runtime_policy_async_requires_entries_when_approval_required()** (5 connections) — `tests/test_model_intelligence.py`
- **_policy_allows_model()** (3 connections) — `aios/core/router.py`
- **test_cost_per_success_accounts_for_reliability()** (3 connections) — `tests/test_model_intelligence.py`
- **test_recommend_change_requires_approval_and_evidence()** (3 connections) — `tests/test_model_intelligence.py`
- **test_recommend_rejects_quality_regression_and_unapproved()** (3 connections) — `tests/test_model_intelligence.py`
- **test_required_capabilities_and_tier()** (3 connections) — `tests/test_model_intelligence.py`
- **test_runtime_registry_enforced_when_entries_present()** (3 connections) — `tests/test_model_intelligence.py`
- **test_select_least_cost_per_success()** (3 connections) — `tests/test_model_intelligence.py`
- **test_select_returns_none_when_nothing_eligible()** (3 connections) — `tests/test_model_intelligence.py`
- **test_unapproved_and_ineligible_models_are_filtered()** (3 connections) — `tests/test_model_intelligence.py`
- **test_runtime_policy_allowlist_blocks_model()** (2 connections) — `tests/test_model_intelligence.py`
- **test_runtime_registry_backward_compat_no_entries()** (2 connections) — `tests/test_model_intelligence.py`
- **test_runtime_registry_required_fails_closed_without_entries()** (2 connections) — `tests/test_model_intelligence.py`
- **test_runtime_registry_unavailable_fallback_warns_when_not_required()** (2 connections) — `tests/test_model_intelligence.py`
- *... and 9 more nodes in this community*

## Relationships

- [Community 577](Community_577.md) (12 shared connections)
- [Community 94](Community_94.md) (9 shared connections)
- [Community 384](Community_384.md) (9 shared connections)
- [Community 20](Community_20.md) (8 shared connections)
- [Community 4](Community_4.md) (2 shared connections)
- [Community 354](Community_354.md) (2 shared connections)
- [Community 71](Community_71.md) (2 shared connections)
- [Community 544](Community_544.md) (1 shared connections)
- [Community 74](Community_74.md) (1 shared connections)
- [Community 308](Community_308.md) (1 shared connections)
- [Community 139](Community_139.md) (1 shared connections)

## Source Files

- `aios/core/providers.py`
- `aios/core/router.py`
- `aios/governance/model_intelligence.py`
- `tests/test_model_intelligence.py`

## Audit Trail

- EXTRACTED: 109 (98%)
- INFERRED: 2 (2%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*