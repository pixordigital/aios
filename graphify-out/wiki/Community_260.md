# Community 260

> 25 nodes · cohesion 0.19

## Key Concepts

- **CalendarEvent** (20 connections) — `aios/db/models.py`
- **test_schedule_exceptions.py** (18 connections) — `tests/test_schedule_exceptions.py`
- **update_event()** (17 connections) — `aios/core/schedule_service.py`
- **get_event()** (16 connections) — `aios/core/schedule_service.py`
- **_make_exception()** (12 connections) — `aios/core/schedule_service.py`
- **reschedule_event()** (11 connections) — `aios/core/schedule_service.py`
- **get_exception()** (9 connections) — `aios/core/schedule_service.py`
- **cancel_event()** (9 connections) — `aios/core/schedule_service.py`
- **busy_ranges()** (7 connections) — `aios/core/schedule_service.py`
- **_rebuild_reminders()** (7 connections) — `aios/core/schedule_service.py`
- **_series()** (7 connections) — `tests/test_schedule_exceptions.py`
- **_list()** (6 connections) — `tests/test_schedule_exceptions.py`
- **test_cancel_occurrence_skips_series()** (6 connections) — `tests/test_schedule_exceptions.py`
- **test_occurrence_on_non_recurring_raises()** (6 connections) — `tests/test_schedule_exceptions.py`
- **test_reminders_materialized_and_cancel()** (6 connections) — `tests/test_schedule_service.py`
- **_validated_fields()** (5 connections) — `aios/core/schedule_service.py`
- **test_reedit_same_occurrence_single_row()** (5 connections) — `tests/test_schedule_exceptions.py`
- **test_reschedule_occurrence_moves_only_it()** (5 connections) — `tests/test_schedule_exceptions.py`
- **test_baseline_and_edit_occurrence()** (4 connections) — `tests/test_schedule_exceptions.py`
- **test_series_update_keeps_exception_titles()** (4 connections) — `tests/test_schedule_exceptions.py`
- **test_api_occurrence_patch_reschedule_delete()** (2 connections) — `tests/test_schedule_exceptions.py`
- **asyncio** (1 connections)
- **Whitelist + normalize update fields (datetimes -> naive UTC).** (1 connections) — `aios/core/schedule_service.py`
- **Single-occurrence override row for one occurrence of a recurring series.** (1 connections) — `aios/core/schedule_service.py`
- **Per-occurrence exceptions for recurring calendar events.** (1 connections) — `tests/test_schedule_exceptions.py`

## Relationships

- [Community 359](Community_359.md) (20 shared connections)
- [Community 405](Community_405.md) (14 shared connections)
- [Community 317](Community_317.md) (11 shared connections)
- [Community 43](Community_43.md) (7 shared connections)
- [Community 9](Community_9.md) (6 shared connections)
- [Community 395](Community_395.md) (3 shared connections)
- [Community 402](Community_402.md) (3 shared connections)
- [Community 290](Community_290.md) (2 shared connections)
- [Community 201](Community_201.md) (2 shared connections)
- [Community 71](Community_71.md) (2 shared connections)
- [Community 357](Community_357.md) (1 shared connections)
- [Community 584](Community_584.md) (1 shared connections)

## Source Files

- `aios/core/schedule_service.py`
- `aios/db/models.py`
- `tests/test_schedule_exceptions.py`
- `tests/test_schedule_service.py`

## Audit Trail

- EXTRACTED: 118 (91%)
- INFERRED: 11 (9%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*