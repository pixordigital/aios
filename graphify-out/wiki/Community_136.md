# Community 136

> 41 nodes · cohesion 0.13

## Key Concepts

- **ExecutionResult** (54 connections) — `aios/core/business_execution.py`
- **test_business_execution_controlled.py** (31 connections) — `tests/test_business_execution_controlled.py`
- **ExecutionRegistry** (30 connections) — `aios/core/business_execution.py`
- **.execute()** (22 connections) — `aios/core/business_execution.py`
- **test_business_execution.py** (13 connections) — `tests/test_business_execution.py`
- **.register()** (12 connections) — `aios/core/business_execution.py`
- **.from_settings()** (11 connections) — `aios/core/business_idempotency.py`
- **_CountingAdapter** (9 connections) — `tests/test_business_execution_controlled.py`
- **test_reclaim_stale_processing_marks_failed_no_reexecute()** (8 connections) — `tests/test_business_execution_controlled.py`
- **test_stale_processing_duplicate_fails_closed_no_reexecute()** (8 connections) — `tests/test_business_execution_controlled.py`
- **DryRunAdapter** (7 connections) — `tests/test_business_execution.py`
- **test_inflight_duplicate_processing_does_not_reexecute()** (7 connections) — `tests/test_business_execution_controlled.py`
- **test_registry_durable_duplicate_replays_stored_result()** (7 connections) — `tests/test_business_execution_controlled.py`
- **test_idempotency_key_required_for_side_effect()** (7 connections) — `tests/test_business_execution.py`
- **test_unapproved_adapter_fails_closed()** (7 connections) — `tests/test_business_execution.py`
- **ExecutionAdapter** (6 connections) — `aios/core/business_execution.py`
- **test_registry_duplicate_claim_returns_duplicate_not_reexecute()** (6 connections) — `tests/test_business_execution_controlled.py`
- **._deny()** (5 connections) — `aios/core/business_execution.py`
- **._replay_idempotency()** (5 connections) — `aios/core/business_execution.py`
- **_backdate_processing()** (5 connections) — `tests/test_business_execution_controlled.py`
- **test_audit_callback_called()** (5 connections) — `tests/test_business_execution.py`
- **test_configured_dry_run_adapter_returns_ok()** (5 connections) — `tests/test_business_execution.py`
- **test_unconfigured_adapter_fails_closed()** (5 connections) — `tests/test_business_execution.py`
- **test_execution_registry_no_adapter_denies()** (5 connections) — `tests/test_business_scope_guards.py`
- **._audit()** (4 connections) — `aios/core/business_execution.py`
- *... and 16 more nodes in this community*

## Relationships

- [Community 13](Community_13.md) (22 shared connections)
- [Community 22](Community_22.md) (14 shared connections)
- [Community 83](Community_83.md) (13 shared connections)
- [Community 95](Community_95.md) (8 shared connections)
- [Community 181](Community_181.md) (6 shared connections)
- [Community 71](Community_71.md) (6 shared connections)
- [Community 139](Community_139.md) (5 shared connections)
- [Community 349](Community_349.md) (4 shared connections)
- [Community 417](Community_417.md) (3 shared connections)
- [Community 426](Community_426.md) (3 shared connections)
- [Email Sending Management](Email_Sending_Management.md) (3 shared connections)
- [Community 343](Community_343.md) (3 shared connections)

## Source Files

- `aios/core/business_execution.py`
- `aios/core/business_idempotency.py`
- `tests/test_business_execution.py`
- `tests/test_business_execution_controlled.py`
- `tests/test_business_scope_guards.py`

## Audit Trail

- EXTRACTED: 161 (75%)
- INFERRED: 54 (25%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*