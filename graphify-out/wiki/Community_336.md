# Community 336

> 14 nodes · cohesion 0.19

## Key Concepts

- **test_pool_advisory_reset.py** (8 connections) — `tests/test_pool_advisory_reset.py`
- **_Conn** (5 connections) — `tests/test_pool_advisory_reset.py`
- **_Cursor** (5 connections) — `tests/test_pool_advisory_reset.py`
- **_release_session_locks()** (4 connections) — `aios/db/engine.py`
- **test_release_session_locks_never_raises()** (3 connections) — `tests/test_pool_advisory_reset.py`
- **test_release_session_locks_unlocks_all_and_closes_cursor()** (3 connections) — `tests/test_pool_advisory_reset.py`
- **.__init__()** (2 connections) — `tests/test_pool_advisory_reset.py`
- **test_reset_hook_registered_for_postgres_pool()** (2 connections) — `tests/test_pool_advisory_reset.py`
- **.cursor()** (1 connections) — `tests/test_pool_advisory_reset.py`
- **.close()** (1 connections) — `tests/test_pool_advisory_reset.py`
- **.execute()** (1 connections) — `tests/test_pool_advisory_reset.py`
- **.__init__()** (1 connections) — `tests/test_pool_advisory_reset.py`
- **pg_advisory_unlock_all() on a DBAPI connection returning to the pool. Session-…** (1 connections) — `aios/db/engine.py`
- **Pool reset must release session advisory locks (cron leader election). Session…** (1 connections) — `tests/test_pool_advisory_reset.py`

## Relationships

- [Community 9](Community_9.md) (2 shared connections)
- [Community 113](Community_113.md) (2 shared connections)

## Source Files

- `aios/db/engine.py`
- `tests/test_pool_advisory_reset.py`

## Audit Trail

- EXTRACTED: 21 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*