# Community 659

> 8 nodes · cohesion 0.25

## Key Concepts

- **test_usage_check_uses_and_commits_its_own_session()** (8 connections) — `tests/test_limits_locking.py`
- **_usage_session()** (7 connections) — `aios/core/limits.py`
- **close()** (1 connections) — `tests/test_limits_locking.py`
- **commit()** (1 connections) — `tests/test_limits_locking.py`
- **__init__()** (1 connections) — `tests/test_limits_locking.py`
- **rollback()** (1 connections) — `tests/test_limits_locking.py`
- **Short session for the usage read + row lock. The lock must not ride on the…** (1 connections) — `aios/core/limits.py`
- **The row lock must not ride on the caller's long-lived turn session.** (1 connections) — `tests/test_limits_locking.py`

## Relationships

- [Community 575](Community_575.md) (2 shared connections)
- [Community 499](Community_499.md) (1 shared connections)
- [Community 481](Community_481.md) (1 shared connections)
- [Community 109](Community_109.md) (1 shared connections)
- [Community 658](Community_658.md) (1 shared connections)
- [Community 178](Community_178.md) (1 shared connections)

## Source Files

- `aios/core/limits.py`
- `tests/test_limits_locking.py`

## Audit Trail

- EXTRACTED: 13 (93%)
- INFERRED: 1 (7%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*