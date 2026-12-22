# Community 317

> 20 nodes · cohesion 0.21

## Key Concepts

- **create_event()** (25 connections) — `aios/core/schedule_service.py`
- **test_schedule_service.py** (22 connections) — `tests/test_schedule_service.py`
- **list_events()** (13 connections) — `aios/core/schedule_service.py`
- **EventAttendee** (11 connections) — `aios/db/models.py`
- **_dt()** (8 connections) — `tests/test_schedule_service.py`
- **test_event_type_slots_buffer_and_min_notice()** (7 connections) — `tests/test_schedule_service.py`
- **test_create_and_list_window_and_org_isolation()** (6 connections) — `tests/test_schedule_service.py`
- **test_agenda_day()** (5 connections) — `tests/test_schedule_service.py`
- **test_freebusy_task_block_and_open_for_agents_excluded()** (5 connections) — `tests/test_schedule_service.py`
- **test_list_events_roundtrip_reminders_and_attendees()** (5 connections) — `tests/test_schedule_service.py`
- **test_recurrence_weekly_and_cap()** (5 connections) — `tests/test_schedule_service.py`
- **test_schedule_request_slot_taken_and_counter_once()** (5 connections) — `tests/test_schedule_service.py`
- **test_is_free_buffer_soft_vs_hard()** (4 connections) — `tests/test_schedule_service.py`
- **test_reschedule_preserves_duration()** (4 connections) — `tests/test_schedule_service.py`
- **_next_monday()** (3 connections) — `tests/test_schedule_service.py`
- **test_next_free_slots_skips_busy_and_work_hours()** (3 connections) — `tests/test_schedule_service.py`
- **test_free_gaps_pure()** (2 connections) — `tests/test_schedule_service.py`
- **Flush only — caller commits.** (1 connections) — `aios/core/schedule_service.py`
- **Native scheduling core: events, free/busy, tasks, event types, agent requests.** (1 connections) — `tests/test_schedule_service.py`
- **REA gapfix: list_events must round-trip reminder offsets (edit UI showed 'no…** (1 connections) — `tests/test_schedule_service.py`

## Relationships

- [Community 359](Community_359.md) (20 shared connections)
- [Community 260](Community_260.md) (11 shared connections)
- [Community 405](Community_405.md) (7 shared connections)
- [Community 9](Community_9.md) (5 shared connections)
- [Community 395](Community_395.md) (4 shared connections)
- [Community 71](Community_71.md) (4 shared connections)
- [Community 402](Community_402.md) (3 shared connections)
- [Community 43](Community_43.md) (2 shared connections)
- [Community 40](Community_40.md) (1 shared connections)
- [Community 357](Community_357.md) (1 shared connections)

## Source Files

- `aios/core/schedule_service.py`
- `aios/db/models.py`
- `tests/test_schedule_service.py`

## Audit Trail

- EXTRACTED: 91 (94%)
- INFERRED: 6 (6%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*