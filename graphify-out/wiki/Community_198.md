# Community 198

> 58 nodes · cohesion 0.05

## Key Concepts

- **cron_scheduler.py** (45 connections) — `aios/core/cron_scheduler.py`
- **publish()** (23 connections) — `aios/core/events.py`
- **run_once()** (22 connections) — `aios/core/cron_scheduler.py`
- **WorkerSettings** (14 connections) — `aios/tasks/worker.py`
- **_crm_mql_stale_tick()** (11 connections) — `aios/core/cron_scheduler.py`
- **_tick()** (11 connections) — `aios/core/cron_scheduler.py`
- **_escalation_digest_tick()** (10 connections) — `aios/core/cron_scheduler.py`
- **_proactive_alerts_tick()** (9 connections) — `aios/core/cron_scheduler.py`
- **_recurring_business_runs_tick()** (9 connections) — `aios/core/cron_scheduler.py`
- **_expire_pending_tick()** (8 connections) — `aios/core/cron_scheduler.py`
- **_secretary_briefing_tick()** (8 connections) — `aios/core/cron_scheduler.py`
- **test_cron_worker.py** (8 connections) — `tests/test_cron_worker.py`
- **test_recurring_business_runs.py** (8 connections) — `tests/test_recurring_business_runs.py`
- **check_sales_drop()** (7 connections) — `aios/tools/proactive_alerts.py`
- **_morning_digest_tick()** (6 connections) — `aios/core/cron_scheduler.py`
- **_recurring_due()** (6 connections) — `aios/core/cron_scheduler.py`
- **_schedule_reminders_tick()** (6 connections) — `aios/core/cron_scheduler.py`
- **cron_tick_job()** (6 connections) — `aios/tasks/worker.py`
- **test_always_on_scheduler.py** (6 connections) — `tests/test_always_on_scheduler.py`
- **_backup_tick()** (5 connections) — `aios/core/cron_scheduler.py`
- **_maybe_publish_org_event()** (5 connections) — `aios/governance/ocp.py`
- **_resolve_backup_script()** (4 connections) — `aios/core/cron_scheduler.py`
- **_backup_audit()** (4 connections) — `aios/core/cron_scheduler.py`
- **test_run_once_on_sqlite()** (4 connections) — `tests/test_cron_worker.py`
- **test_recurring_business_runs_tick_arms_empty_last_created_at()** (4 connections) — `tests/test_recurring_business_runs.py`
- *... and 33 more nodes in this community*

## Relationships

- [Community 481](Community_481.md) (13 shared connections)
- [Community 1](Community_1.md) (10 shared connections)
- [Wizard Smoke Testing](Wizard_Smoke_Testing.md) (9 shared connections)
- [Community 495](Community_495.md) (6 shared connections)
- [Community 108](Community_108.md) (6 shared connections)
- [Community 9](Community_9.md) (5 shared connections)
- [Community 40](Community_40.md) (5 shared connections)
- [Community 498](Community_498.md) (4 shared connections)
- [Community 86](Community_86.md) (4 shared connections)
- [Community 51](Community_51.md) (4 shared connections)
- [Metrics Exposure](Metrics_Exposure.md) (3 shared connections)
- [Community 412](Community_412.md) (3 shared connections)

## Source Files

- `aios/core/cron_scheduler.py`
- `aios/core/events.py`
- `aios/governance/ocp.py`
- `aios/tasks/worker.py`
- `aios/tools/proactive_alerts.py`
- `pendingwork.md`
- `tests/test_always_on_scheduler.py`
- `tests/test_cron_worker.py`
- `tests/test_recurring_business_runs.py`

## Audit Trail

- EXTRACTED: 158 (77%)
- INFERRED: 47 (23%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*