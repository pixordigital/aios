# Community 164

> 18 nodes · cohesion 0.18

## Key Concepts

- **runtime_role()** (15 connections) — `aios/config.py`
- **test_runtime_role.py** (12 connections) — `tests/test_runtime_role.py`
- **channels_are_remote()** (10 connections) — `aios/config.py`
- **runs_channels()** (9 connections) — `aios/config.py`
- **test_role_matrix()** (6 connections) — `tests/test_runtime_role.py`
- **.start()** (4 connections) — `aios/channels/email_.py`
- **runs_cron()** (4 connections) — `aios/config.py`
- **ensure_storage()** (4 connections) — `aios/core/storage.py`
- **test_all_role_uses_local_manager()** (4 connections) — `tests/test_runtime_role.py`
- **test_api_role_enqueues_channel_sync()** (4 connections) — `tests/test_runtime_role.py`
- **test_role_is_case_and_space_insensitive()** (3 connections) — `tests/test_runtime_role.py`
- **asyncio** (2 connections)
- **fake_sync()** (1 connections) — `tests/test_runtime_role.py`
- **fake_enqueue()** (1 connections) — `tests/test_runtime_role.py`
- **parametrize** (1 connections)
- **Only the gateway and the single-process role own channel pollers.** (1 connections) — `aios/config.py`
- **API replicas must ask the gateway to start/stop adapters.** (1 connections) — `aios/config.py`
- **Runtime role split — API must not own pollers or cron in split mode.** (1 connections) — `tests/test_runtime_role.py`

## Relationships

- [Community 226](Community_226.md) (7 shared connections)
- [Community 484](Community_484.md) (5 shared connections)
- [Community 216](Community_216.md) (4 shared connections)
- [Community 346](Community_346.md) (4 shared connections)
- [Community 279](Community_279.md) (3 shared connections)
- [Community 684](Community_684.md) (2 shared connections)
- [Community 353](Community_353.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `aios/channels/email_.py`
- `aios/config.py`
- `aios/core/storage.py`
- `tests/test_runtime_role.py`

## Audit Trail

- EXTRACTED: 53 (96%)
- INFERRED: 2 (4%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*