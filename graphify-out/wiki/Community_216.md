# Community 216

> 87 nodes · cohesion 0.04

## Key Concepts

- **get_redis_pool()** (51 connections) — `aios/tasks/queue.py`
- **dispatch_inbound()** (33 connections) — `aios/core/dispatch.py`
- **telegram.py** (29 connections) — `aios/channels/telegram.py`
- **test_shared_state.py** (26 connections) — `tests/test_shared_state.py`
- **channels/manager.py** (21 connections) — `aios/channels/manager.py`
- **email_.py** (19 connections) — `aios/channels/email_.py`
- **EmailChannel** (18 connections) — `aios/channels/email_.py`
- **process_inbound()** (18 connections) — `aios/tasks/jobs.py`
- **channels/base.py** (17 connections) — `aios/channels/base.py`
- **telegram_webhook()** (14 connections) — `aios/api/telegram_webhook.py`
- **dispatch.py** (11 connections) — `aios/core/dispatch.py`
- **_cached_context_is_fresh()** (9 connections) — `aios/core/agent.py`
- **acquire_lease()** (9 connections) — `aios/tasks/queue.py`
- **release_lease()** (9 connections) — `aios/tasks/queue.py`
- **web.py** (9 connections) — `aios/channels/web.py`
- **._handle_callback()** (8 connections) — `aios/channels/telegram.py`
- **test_health_refresh_applies_shared_stopped_status()** (8 connections) — `tests/test_shared_state.py`
- **asyncio** (8 connections)
- **SavedContext** (7 connections) — `aios/core/context_manager.py`
- **FakeHealthPool** (7 connections) — `tests/test_shared_state.py`
- **._claim_mailbox()** (7 connections) — `aios/channels/email_.py`
- **._poll_loop()** (7 connections) — `aios/channels/email_.py`
- **renew_lease()** (7 connections) — `aios/tasks/queue.py`
- **test_health_status_is_published_to_redis()** (7 connections) — `tests/test_shared_state.py`
- **FakeLeasePool** (6 connections) — `tests/test_shared_state.py`
- *... and 62 more nodes in this community*

## Relationships

- [Community 226](Community_226.md) (17 shared connections)
- [Community 114](Community_114.md) (16 shared connections)
- [Community 90](Community_90.md) (10 shared connections)
- [Community 658](Community_658.md) (10 shared connections)
- [Community 87](Community_87.md) (8 shared connections)
- [Community 229](Community_229.md) (8 shared connections)
- [Community 311](Community_311.md) (8 shared connections)
- [Community 217](Community_217.md) (7 shared connections)
- [Community 40](Community_40.md) (6 shared connections)
- [Community 212](Community_212.md) (5 shared connections)
- [Community 102](Community_102.md) (5 shared connections)
- [Community 230](Community_230.md) (5 shared connections)

## Source Files

- `.opencode/skills/backend-patterns/SKILL.md`
- `aios/api/telegram_webhook.py`
- `aios/channels/base.py`
- `aios/channels/email_.py`
- `aios/channels/manager.py`
- `aios/channels/telegram.py`
- `aios/channels/web.py`
- `aios/core/agent.py`
- `aios/core/context_manager.py`
- `aios/core/dispatch.py`
- `aios/tasks/jobs.py`
- `aios/tasks/queue.py`
- `pendingwork.md`
- `tests/test_shared_state.py`

## Audit Trail

- EXTRACTED: 309 (92%)
- INFERRED: 26 (8%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*