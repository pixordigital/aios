# Community 13

> 44 nodes · cohesion 0.07

## Key Concepts

- **business_execution_service.py** (26 connections) — `aios/core/business_execution_service.py`
- **InMemoryIdempotencyStore** (16 connections) — `aios/core/business_execution.py`
- **get_business_idempotency_store()** (16 connections) — `aios/core/business_execution_service.py`
- **build_controlled_business_registry()** (14 connections) — `aios/core/business_execution_service.py`
- **execute_controlled_business_action()** (14 connections) — `aios/core/business_execution_service.py`
- **is_business_idempotency_durable()** (8 connections) — `aios/core/business_execution_service.py`
- **IdempotencyStore** (7 connections) — `aios/core/business_execution.py`
- **Any** (7 connections)
- **Business Readiness Status** (7 connections) — `docs/BUSINESS_READINESS_STATUS.md`
- **_idempotency_required()** (6 connections) — `aios/core/business_execution_service.py`
- **Implemented now (code-gated / fail-closed)** (6 connections) — `docs/BUSINESS_READINESS_STATUS.md`
- **_resolve_settings()** (5 connections) — `aios/core/business_execution_service.py`
- **reclaim_stale_business_idempotency_processing()** (5 connections) — `aios/core/business_execution_service.py`
- **test_controlled_allows_in_memory_when_explicitly_opted_out()** (5 connections) — `tests/test_business_execution_controlled.py`
- **test_controlled_registry_fail_closed_without_explicit_approval()** (4 connections) — `tests/test_business_execution_controlled.py`
- **test_controlled_service_executes_only_with_explicit_approval_and_config()** (4 connections) — `tests/test_business_execution_controlled.py`
- **test_controlled_service_requires_idempotency_for_side_effect()** (4 connections) — `tests/test_business_execution_controlled.py`
- **test_controlled_side_effect_fails_closed_without_durable_store()** (4 connections) — `tests/test_business_execution_controlled.py`
- **test_controlled_side_effect_requires_org_scope()** (4 connections) — `tests/test_business_execution_controlled.py`
- **.__init__()** (3 connections) — `aios/core/business_execution.py`
- **.claim()** (2 connections) — `aios/core/business_execution.py`
- **sender()** (2 connections) — `tests/test_business_execution_controlled.py`
- **test_process_local_idempotency_store_singleton()** (2 connections) — `tests/test_business_execution_controlled.py`
- **Protocol** (2 connections)
- **Verification evidence (commands/results)** (2 connections) — `docs/BUSINESS_READINESS_STATUS.md`
- *... and 19 more nodes in this community*

## Relationships

- [Community 136](Community_136.md) (22 shared connections)
- [Community 22](Community_22.md) (7 shared connections)
- [Community 95](Community_95.md) (6 shared connections)
- [Community 51](Community_51.md) (5 shared connections)
- [Community 382](Community_382.md) (4 shared connections)
- [Community 153](Community_153.md) (3 shared connections)
- [Community 83](Community_83.md) (3 shared connections)
- [Community 283](Community_283.md) (2 shared connections)
- [Community 609](Community_609.md) (2 shared connections)
- [Community 279](Community_279.md) (2 shared connections)
- [Community 20](Community_20.md) (1 shared connections)
- [Community 226](Community_226.md) (1 shared connections)

## Source Files

- `aios/core/business_execution.py`
- `aios/core/business_execution_service.py`
- `docs/BUSINESS_READINESS_STATUS.md`
- `tests/test_business_execution_controlled.py`

## Audit Trail

- EXTRACTED: 109 (87%)
- INFERRED: 17 (13%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*