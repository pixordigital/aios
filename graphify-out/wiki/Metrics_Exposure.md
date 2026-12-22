# Metrics Exposure

> 32 nodes · cohesion 0.08

## Key Concepts

- **test_worker_registry.py** (19 connections) — `tests/test_worker_registry.py`
- **_registered_names()** (9 connections) — `tests/test_worker_registry.py`
- **get_metrics()** (7 connections) — `aios/metrics.py`
- **_registry()** (7 connections) — `aios/tasks/worker.py`
- **_aliased()** (6 connections) — `aios/tasks/worker.py`
- **budget_alert_job()** (5 connections) — `aios/tasks/jobs.py`
- **test_alias_wrapper_delegates()** (3 connections) — `tests/test_worker_registry.py`
- **test_budget_alert_job_noops_without_org()** (3 connections) — `tests/test_worker_registry.py`
- **test_budget_alert_job_registered()** (3 connections) — `tests/test_worker_registry.py`
- **test_inbound_lock_outlives_job_timeout()** (3 connections) — `tests/test_worker_registry.py`
- **test_phantom_jobs_still_unregistered()** (3 connections) — `tests/test_worker_registry.py`
- **test_registry_keeps_originals()** (3 connections) — `tests/test_worker_registry.py`
- **_ensure_registry()** (2 connections) — `aios/metrics.py`
- **test_all_qualified_enqueue_names_resolve()** (2 connections) — `tests/test_worker_registry.py`
- **test_bare_names_still_resolve()** (2 connections) — `tests/test_worker_registry.py`
- **test_process_inbound_registered_bare()** (2 connections) — `tests/test_worker_registry.py`
- **test_process_inbound_registered_qualified()** (2 connections) — `tests/test_worker_registry.py`
- **test_registry_does_not_mutate_originals()** (2 connections) — `tests/test_worker_registry.py`
- **wrapper()** (1 connections) — `aios/tasks/worker.py`
- **sample()** (1 connections) — `tests/test_worker_registry.py`
- **get** (1 connections)
- **Response** (1 connections)
- **Expose Prometheus metrics in the text exposition format.** (1 connections) — `aios/metrics.py`
- **Delivered by limits.py when a budget crosses 80/90/100%. This job did not…** (1 connections) — `aios/tasks/jobs.py`
- **Register fn under an alternate name. ARQ keys its function registry on…** (1 connections) — `aios/tasks/worker.py`
- *... and 7 more nodes in this community*

## Relationships

- [Community 40](Community_40.md) (5 shared connections)
- [Community 198](Community_198.md) (3 shared connections)
- [Community 382](Community_382.md) (2 shared connections)
- [Community 561](Community_561.md) (1 shared connections)
- [Community 68](Community_68.md) (1 shared connections)
- [Community 498](Community_498.md) (1 shared connections)

## Source Files

- `aios/metrics.py`
- `aios/tasks/jobs.py`
- `aios/tasks/worker.py`
- `tests/test_worker_registry.py`

## Audit Trail

- EXTRACTED: 49 (89%)
- INFERRED: 6 (11%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*