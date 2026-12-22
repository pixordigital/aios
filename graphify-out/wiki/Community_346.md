# Community 346

> 19 nodes · cohesion 0.13

## Key Concepts

- **lifespan()** (25 connections) — `aios/main.py`
- **check_connection_budget()** (11 connections) — `aios/db/engine.py`
- **restore_all_orgs()** (10 connections) — `aios/core/whatsapp_guard.py`
- **init_db()** (8 connections) — `aios/db/engine.py`
- **.on_startup()** (7 connections) — `aios/tasks/worker.py`
- **close_pool()** (5 connections) — `aios/tasks/queue.py`
- **runs_telemetry_flush()** (4 connections) — `aios/config.py`
- **_is_postgres()** (3 connections) — `aios/db/engine.py`
- **.on_shutdown()** (2 connections) — `aios/tasks/worker.py`
- **_guard_resync()** (2 connections) — `aios/tasks/worker.py`
- **test_connection_budget_skips_non_postgres()** (2 connections) — `tests/test_platform_settings.py`
- **FastAPI** (2 connections)
- **Pós-deploy (auto)** (2 connections) — `deploy/coolify-one-click.md`
- **_failover_watch()** (1 connections) — `aios/main.py`
- **_flush_telemetry()** (1 connections) — `aios/main.py`
- **_health_sync()** (1 connections) — `aios/main.py`
- **_log_scheduler()** (1 connections) — `aios/main.py`
- **Rehydrate every org. Called at API and worker boot.** (1 connections) — `aios/core/whatsapp_guard.py`
- **Per-process pool budget vs the server's max_connections. `pool_size +…** (1 connections) — `aios/db/engine.py`

## Relationships

- [Community 279](Community_279.md) (8 shared connections)
- [Community 164](Community_164.md) (4 shared connections)
- [Community 40](Community_40.md) (4 shared connections)
- [Community 284](Community_284.md) (4 shared connections)
- [Community 9](Community_9.md) (3 shared connections)
- [Community 226](Community_226.md) (2 shared connections)
- [Community 156](Community_156.md) (2 shared connections)
- [Community 1](Community_1.md) (2 shared connections)
- [Community 308](Community_308.md) (2 shared connections)
- [Community 658](Community_658.md) (2 shared connections)
- [Community 198](Community_198.md) (2 shared connections)
- [Community 435](Community_435.md) (1 shared connections)

## Source Files

- `aios/config.py`
- `aios/core/whatsapp_guard.py`
- `aios/db/engine.py`
- `aios/main.py`
- `aios/tasks/queue.py`
- `aios/tasks/worker.py`
- `deploy/coolify-one-click.md`
- `tests/test_platform_settings.py`

## Audit Trail

- EXTRACTED: 59 (88%)
- INFERRED: 8 (12%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*