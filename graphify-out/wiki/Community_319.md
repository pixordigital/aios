# Community 319

> 41 nodes · cohesion 0.12

## Key Concepts

- **fleet_verify.py** (30 connections) — `aios/core/fleet_verify.py`
- **test_fleet_verify.py** (23 connections) — `tests/test_fleet_verify.py`
- **start_fleet_verification()** (21 connections) — `aios/core/fleet_verify.py`
- **run_fleet_verification()** (18 connections) — `aios/core/fleet_verify.py`
- **get_fleet_state()** (15 connections) — `aios/core/fleet_verify.py`
- **_agent()** (9 connections) — `tests/test_fleet_verify.py`
- **cancel_fleet_verification()** (9 connections) — `aios/core/fleet_verify.py`
- **_save()** (9 connections) — `aios/core/fleet_verify.py`
- **FleetVerifyError** (8 connections) — `aios/core/fleet_verify.py`
- **test_cancel_marks_run_cancelled_and_verifies_nothing()** (8 connections) — `tests/test_fleet_verify.py`
- **_one()** (7 connections) — `aios/core/fleet_verify.py`
- **test_in_process_fallback_runs_when_enqueue_is_unavailable()** (7 connections) — `tests/test_fleet_verify.py`
- **test_no_active_agents_raises_and_releases_the_lock()** (7 connections) — `tests/test_fleet_verify.py`
- **test_run_records_failure_and_marks_agent_unverified()** (7 connections) — `tests/test_fleet_verify.py`
- **asyncio** (7 connections)
- **_redis()** (6 connections) — `aios/core/fleet_verify.py`
- **test_second_start_while_running_is_idempotent()** (6 connections) — `tests/test_fleet_verify.py`
- **test_start_only_queues_active_agents_of_the_org()** (6 connections) — `tests/test_fleet_verify.py`
- **_release_lock()** (5 connections) — `aios/core/fleet_verify.py`
- **test_run_verifies_every_agent_and_persists_evidence()** (5 connections) — `tests/test_fleet_verify.py`
- **_Job** (4 connections) — `tests/test_fleet_verify.py`
- **_memory()** (4 connections) — `tests/test_fleet_verify.py`
- **_acquire_lock()** (4 connections) — `aios/core/fleet_verify.py`
- **_now()** (4 connections) — `aios/core/fleet_verify.py`
- **_enqueue()** (4 connections) — `tests/test_fleet_verify.py`
- *... and 16 more nodes in this community*

## Relationships

- [Community 14](Community_14.md) (8 shared connections)
- [Community 484](Community_484.md) (7 shared connections)
- [Community 684](Community_684.md) (7 shared connections)
- [Community 658](Community_658.md) (6 shared connections)
- [Community 217](Community_217.md) (3 shared connections)
- [Community 561](Community_561.md) (3 shared connections)
- [Community 435](Community_435.md) (3 shared connections)
- [Community 226](Community_226.md) (3 shared connections)
- [Community 9](Community_9.md) (3 shared connections)
- [Community 216](Community_216.md) (2 shared connections)
- [Community 40](Community_40.md) (2 shared connections)
- [Community 733](Community_733.md) (2 shared connections)

## Source Files

- `aios/core/fleet_verify.py`
- `aios/tasks/jobs.py`
- `tests/test_fleet_verify.py`

## Audit Trail

- EXTRACTED: 143 (91%)
- INFERRED: 15 (9%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*