# Community 238

> 25 nodes · cohesion 0.09

## Key Concepts

- **fake_publish()** (10 connections) — `tests/test_events_bus.py`
- **_freeze_cron_clock()** (8 connections) — `tests/test_events_bus.py`
- **test_crm_non_stage_edit_does_not_publish()** (7 connections) — `tests/test_events_bus.py`
- **test_crm_stage_change_publishes_event()** (7 connections) — `tests/test_events_bus.py`
- **test_mql_stale_tick_publishes_instead_of_texting()** (7 connections) — `tests/test_events_bus.py`
- **test_mql_tick_still_runs_after_a_delayed_worker()** (6 connections) — `tests/test_events_bus.py`
- **test_sales_drop_tick_publishes_instead_of_texting()** (6 connections) — `tests/test_events_bus.py`
- **test_mql_tick_does_not_run_before_its_hour()** (4 connections) — `tests/test_events_bus.py`
- **test_sales_drop_tick_skips_org_that_did_not_opt_in()** (4 connections) — `tests/test_events_bus.py`
- **now()** (1 connections) — `tests/test_events_bus.py`
- **fake_publish()** (1 connections) — `tests/test_events_bus.py`
- **fake_publish()** (1 connections) — `tests/test_events_bus.py`
- **fake_publish()** (1 connections) — `tests/test_events_bus.py`
- **must_not_text()** (1 connections) — `tests/test_events_bus.py`
- **fake_publish()** (1 connections) — `tests/test_events_bus.py`
- **fake_publish()** (1 connections) — `tests/test_events_bus.py`
- **fake_check()** (1 connections) — `tests/test_events_bus.py`
- **fake_publish()** (1 connections) — `tests/test_events_bus.py`
- **must_not_send()** (1 connections) — `tests/test_events_bus.py`
- **fake_publish()** (1 connections) — `tests/test_events_bus.py`
- **A tick that fires at 09:47 (restart, GC pause) must still report.** (1 connections) — `tests/test_events_bus.py`
- **A real deal transition must put a follow-up signal on the bus.** (1 connections) — `tests/test_events_bus.py`
- **Saving a deal without moving it is not news.** (1 connections) — `tests/test_events_bus.py`
- **Pin the tick's clock into its active window. The ticks self-skip unless the…** (1 connections) — `tests/test_events_bus.py`
- **The 09:00 sweep must report the stall, not message the owner itself. Asserts on…** (1 connections) — `tests/test_events_bus.py`

## Relationships

- [Community 380](Community_380.md) (9 shared connections)
- [Community 245](Community_245.md) (4 shared connections)
- [Community 495](Community_495.md) (2 shared connections)
- [Community 109](Community_109.md) (2 shared connections)
- [Community 500](Community_500.md) (2 shared connections)

## Source Files

- `tests/test_events_bus.py`

## Audit Trail

- EXTRACTED: 34 (72%)
- INFERRED: 13 (28%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*