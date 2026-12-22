# Community 102

> 47 nodes · cohesion 0.07

## Key Concepts

- **write_dlq()** (31 connections) — `aios/core/dead_letter.py`
- **DeadLetter** (24 connections) — `aios/db/models.py`
- **test_dead_letter.py** (20 connections) — `tests/test_dead_letter.py`
- **dead_letter.py** (18 connections) — `aios/core/dead_letter.py`
- **retry_dlq()** (15 connections) — `aios/core/dead_letter.py`
- **list_dlq_for_org()** (9 connections) — `aios/core/dead_letter.py`
- **list_dlq()** (8 connections) — `aios/core/dead_letter.py`
- **test_dlq_retry_sets_status()** (8 connections) — `tests/test_dead_letter.py`
- **test_write_dlq_retry_reuses_same_id()** (8 connections) — `tests/test_dlq_no_duplicate.py`
- **test_dlq_insert_retry_uses_org_bound_session()** (7 connections) — `tests/test_dead_letter.py`
- **test_write_dlq_retry_does_not_create_duplicate_rows()** (7 connections) — `tests/test_dlq_no_duplicate.py`
- **_entry_to_dict()** (6 connections) — `aios/core/dead_letter.py`
- **test_list_dlq_for_org_is_org_scoped_and_excludes_retried()** (6 connections) — `tests/test_dead_letter.py`
- **clear_dlq()** (5 connections) — `aios/core/dead_letter.py`
- **_now()** (5 connections) — `aios/db/models.py`
- **_admin_headers()** (5 connections) — `tests/test_dead_letter.py`
- **test_dlq_empty()** (4 connections) — `tests/test_dead_letter.py`
- **test_dlq_clear()** (3 connections) — `tests/test_dead_letter.py`
- **test_dlq_insert_and_list()** (3 connections) — `tests/test_dead_letter.py`
- **test_entry_to_dict_maps_fields()** (3 connections) — `tests/test_dead_letter.py`
- **test_dlq_retry_missing_returns_404()** (2 connections) — `tests/test_dead_letter.py`
- **flaky_db_session()** (2 connections) — `tests/test_dlq_no_duplicate.py`
- **asyncio** (2 connections)
- **add()** (1 connections) — `tests/test_dead_letter.py`
- **commit()** (1 connections) — `tests/test_dead_letter.py`
- *... and 22 more nodes in this community*

## Relationships

- [Community 435](Community_435.md) (11 shared connections)
- [Community 684](Community_684.md) (8 shared connections)
- [Community 9](Community_9.md) (8 shared connections)
- [Community 104](Community_104.md) (6 shared connections)
- [Community 216](Community_216.md) (5 shared connections)
- [Community 154](Community_154.md) (4 shared connections)
- [Community 87](Community_87.md) (3 shared connections)
- [Community 412](Community_412.md) (3 shared connections)
- [Community 170](Community_170.md) (2 shared connections)
- [Community 382](Community_382.md) (2 shared connections)
- [Community 46](Community_46.md) (2 shared connections)
- [Community 290](Community_290.md) (2 shared connections)

## Source Files

- `aios/core/dead_letter.py`
- `aios/db/models.py`
- `tests/test_dead_letter.py`
- `tests/test_dlq_no_duplicate.py`

## Audit Trail

- EXTRACTED: 129 (87%)
- INFERRED: 19 (13%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*