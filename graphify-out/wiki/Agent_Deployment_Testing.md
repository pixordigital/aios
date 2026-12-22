# Agent Deployment Testing

> 25 nodes · cohesion 0.16

## Key Concepts

- **test_deploy_agents.py** (19 connections) — `tests/test_deploy_agents.py`
- **FakeDB** (9 connections) — `tests/test_deploy_agents.py`
- **_patch_common()** (9 connections) — `tests/test_deploy_agents.py`
- **test_all_failed_probes_write_no_agent_rows()** (9 connections) — `tests/test_deploy_agents.py`
- **test_apply_isolates_failed_probe_and_bounds_concurrency()** (7 connections) — `tests/test_deploy_agents.py`
- **test_missing_credentials_refuse_before_backup()** (7 connections) — `tests/test_deploy_agents.py`
- **_agent()** (6 connections) — `tests/test_deploy_agents.py`
- **test_dry_run_is_default_and_writes_only_snapshot()** (6 connections) — `tests/test_deploy_agents.py`
- **test_named_archived_agent_skipped_and_unknown_refused()** (6 connections) — `tests/test_deploy_agents.py`
- **asyncio** (6 connections)
- **_session()** (3 connections) — `tests/test_deploy_agents.py`
- **forbidden()** (3 connections) — `tests/test_deploy_agents.py`
- **_healthy()** (2 connections) — `tests/test_deploy_agents.py`
- **probe()** (2 connections) — `tests/test_deploy_agents.py`
- **.commit()** (1 connections) — `tests/test_deploy_agents.py`
- **.get()** (1 connections) — `tests/test_deploy_agents.py`
- **.__init__()** (1 connections) — `tests/test_deploy_agents.py`
- **load()** (1 connections) — `tests/test_deploy_agents.py`
- **factory()** (1 connections) — `tests/test_deploy_agents.py`
- **forbidden()** (1 connections) — `tests/test_deploy_agents.py`
- **probe()** (1 connections) — `tests/test_deploy_agents.py`
- **deploy()** (1 connections) — `tests/test_deploy_agents.py`
- **forbidden()** (1 connections) — `tests/test_deploy_agents.py`
- **noop()** (1 connections) — `tests/test_deploy_agents.py`
- **Offline tests for scripts/deploy_agents.py — provider and DB are mocked.** (1 connections) — `tests/test_deploy_agents.py`

## Relationships

- [Community 71](Community_71.md) (2 shared connections)
- [Community 609](Community_609.md) (1 shared connections)
- [Community 217](Community_217.md) (1 shared connections)
- [Community 561](Community_561.md) (1 shared connections)
- [Community 154](Community_154.md) (1 shared connections)
- [Community 357](Community_357.md) (1 shared connections)

## Source Files

- `tests/test_deploy_agents.py`

## Audit Trail

- EXTRACTED: 46 (82%)
- INFERRED: 10 (18%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*