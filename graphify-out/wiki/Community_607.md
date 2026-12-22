# Community 607

> 27 nodes · cohesion 0.13

## Key Concepts

- **test_seat_limits.py** (22 connections) — `tests/test_seat_limits.py`
- **seat_allows_model()** (12 connections) — `aios/core/limits.py`
- **_org()** (11 connections) — `tests/test_seat_limits.py`
- **normalize_allowed_models()** (9 connections) — `aios/core/limits.py`
- **test_worker_websocket_seat_identity_enforces_model()** (8 connections) — `tests/test_seat_limits.py`
- **test_check_org_limits_denies_membership_model_mismatch()** (5 connections) — `tests/test_seat_limits.py`
- **test_membership_allowed_models_used_without_org_seats()** (3 connections) — `tests/test_seat_limits.py`
- **test_missing_model_never_enforces_seat()** (3 connections) — `tests/test_seat_limits.py`
- **test_org_seats_override_membership()** (3 connections) — `tests/test_seat_limits.py`
- **test_seat_allows_model_allows_listed_model()** (3 connections) — `tests/test_seat_limits.py`
- **test_seat_allows_model_denies_unlisted_model()** (3 connections) — `tests/test_seat_limits.py`
- **test_seat_allows_model_empty_config_allows()** (3 connections) — `tests/test_seat_limits.py`
- **test_seat_allows_model_other_seat_unlisted_denies()** (3 connections) — `tests/test_seat_limits.py`
- **Any** (3 connections)
- **get()** (2 connections) — `tests/test_seat_limits.py`
- **test_normalize_allowed_models_dedupes_and_clears()** (2 connections) — `tests/test_seat_limits.py`
- **get()** (2 connections) — `tests/test_seat_limits.py`
- **execute()** (1 connections) — `tests/test_seat_limits.py`
- **scalar_one_or_none()** (1 connections) — `tests/test_seat_limits.py`
- **execute()** (1 connections) — `tests/test_seat_limits.py`
- **__init__()** (1 connections) — `tests/test_seat_limits.py`
- **scalar_one_or_none()** (1 connections) — `tests/test_seat_limits.py`
- **SimpleNamespace** (1 connections)
- **Normalize per-user model allowlist. Empty/None -> None (plan governs). Accepts…** (1 connections) — `aios/core/limits.py`
- **Per-seat allowed models. org.extra_data.seats wins; else membership row. Gate…** (1 connections) — `aios/core/limits.py`
- *... and 2 more nodes in this community*

## Relationships

- [Community 499](Community_499.md) (4 shared connections)
- [Community 658](Community_658.md) (3 shared connections)
- [Community 740](Community_740.md) (3 shared connections)
- [Community 179](Community_179.md) (2 shared connections)
- [Community 182](Community_182.md) (2 shared connections)
- [Community 495](Community_495.md) (1 shared connections)
- [Community 197](Community_197.md) (1 shared connections)
- [Community 684](Community_684.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)
- [Community 357](Community_357.md) (1 shared connections)

## Source Files

- `aios/core/limits.py`
- `tests/test_seat_limits.py`

## Audit Trail

- EXTRACTED: 63 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*