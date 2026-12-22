# Community 481

> 58 nodes · cohesion 0.08

## Key Concepts

- **test_rls_context.py** (33 connections) — `tests/test_rls_context.py`
- **reset_rls_org_id()** (26 connections) — `aios/db/rls.py`
- **bind_session_rls()** (22 connections) — `aios/db/rls.py`
- **_FakeSession** (19 connections) — `tests/test_rls_context.py`
- **apply_rls_org_context()** (19 connections) — `aios/db/rls.py`
- **rls.py** (19 connections) — `aios/db/rls.py`
- **set_rls_org_id()** (16 connections) — `aios/db/rls.py`
- **agent_run()** (13 connections) — `aios/tasks/jobs.py`
- **asyncio** (13 connections)
- **rls_tenant_probe.py** (12 connections) — `scripts/rls_tenant_probe.py`
- **rls_context_enabled()** (8 connections) — `aios/db/rls.py`
- **channel_sync_job()** (8 connections) — `aios/tasks/jobs.py`
- **.execute()** (7 connections) — `aios/db/backends/sqlalchemy_backend.py`
- **test_sqlalchemy_backend_applies_rls_once()** (7 connections) — `tests/test_rls_context.py`
- **test_sqlalchemy_backend_noop_on_sqlite()** (7 connections) — `tests/test_rls_context.py`
- **normalize_org_id()** (6 connections) — `aios/db/rls.py`
- **main()** (6 connections) — `scripts/rls_tenant_probe.py`
- **_request_app()** (6 connections) — `tests/test_rls_context.py`
- **test_bind_session_rls_sets_and_applies()** (6 connections) — `tests/test_rls_context.py`
- **test_rls_applies_set_config_on_postgres()** (6 connections) — `tests/test_rls_context.py`
- **test_rls_explicit_org_overrides_contextvar()** (6 connections) — `tests/test_rls_context.py`
- **test_rls_noop_on_sqlite_even_when_enabled()** (6 connections) — `tests/test_rls_context.py`
- **test_rls_noop_when_disabled()** (6 connections) — `tests/test_rls_context.py`
- **test_rls_noop_when_org_missing()** (6 connections) — `tests/test_rls_context.py`
- **test_sqlalchemy_backend_bind_org_applies()** (6 connections) — `tests/test_rls_context.py`
- *... and 33 more nodes in this community*

## Relationships

- [Community 109](Community_109.md) (15 shared connections)
- [Community 198](Community_198.md) (13 shared connections)
- [Community 382](Community_382.md) (12 shared connections)
- [Community 658](Community_658.md) (4 shared connections)
- [Community 40](Community_40.md) (4 shared connections)
- [Community 280](Community_280.md) (3 shared connections)
- [Community 733](Community_733.md) (3 shared connections)
- [Community 561](Community_561.md) (3 shared connections)
- [Community 584](Community_584.md) (3 shared connections)
- [Community 500](Community_500.md) (2 shared connections)
- [Community 25](Community_25.md) (2 shared connections)
- [Community 412](Community_412.md) (2 shared connections)

## Source Files

- `aios/db/backends/sqlalchemy_backend.py`
- `aios/db/rls.py`
- `aios/tasks/jobs.py`
- `scripts/rls_tenant_probe.py`
- `tests/test_rls_context.py`

## Audit Trail

- EXTRACTED: 204 (91%)
- INFERRED: 21 (9%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*