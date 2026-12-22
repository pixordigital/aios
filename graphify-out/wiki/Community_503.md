# Community 503

> 31 nodes · cohesion 0.10

## Key Concepts

- **scheduler.py** (29 connections) — `aios/core/scheduler.py`
- **wakeup_agent()** (13 connections) — `aios/core/scheduler.py`
- **_install()** (9 connections) — `tests/test_wakeup_agent.py`
- **test_wakeup_agent.py** (8 connections) — `tests/test_wakeup_agent.py`
- **_coalesce_load()** (6 connections) — `aios/core/scheduler.py`
- **test_wakeup_coalesce_survives_restart_via_redis()** (6 connections) — `tests/test_paperclip_apply.py`
- **_FakeRedis** (5 connections) — `tests/test_paperclip_apply.py`
- **AgentState** (4 connections) — `aios/core/scheduler.py`
- **_FakeDB** (4 connections) — `tests/test_wakeup_agent.py`
- **_coalesce_store()** (4 connections) — `aios/core/scheduler.py`
- **test_wakeup_agent_coalesces_within_window()** (4 connections) — `tests/test_wakeup_agent.py`
- **test_wakeup_over_budget_skips_enqueue()** (4 connections) — `tests/test_wakeup_agent.py`
- **test_wakeup_within_budget_enqueues_proactive_job()** (4 connections) — `tests/test_wakeup_agent.py`
- **_normalize_pending()** (3 connections) — `aios/core/scheduler.py`
- **_wakeup_redis_key()** (3 connections) — `aios/core/scheduler.py`
- **asyncio** (3 connections)
- **Enum** (2 connections)
- **SchedulerPolicy** (1 connections) — `aios/core/scheduler.py`
- **.get()** (1 connections) — `tests/test_paperclip_apply.py`
- **.__init__()** (1 connections) — `tests/test_paperclip_apply.py`
- **.set()** (1 connections) — `tests/test_paperclip_apply.py`
- **_pool()** (1 connections) — `tests/test_paperclip_apply.py`
- **.__aenter__()** (1 connections) — `tests/test_wakeup_agent.py`
- **.__aexit__()** (1 connections) — `tests/test_wakeup_agent.py`
- **_enqueue_job()** (1 connections) — `tests/test_wakeup_agent.py`
- *... and 6 more nodes in this community*

## Relationships

- [Community 498](Community_498.md) (5 shared connections)
- [Community 671](Community_671.md) (3 shared connections)
- [Community 216](Community_216.md) (3 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 684](Community_684.md) (2 shared connections)
- [Community 495](Community_495.md) (2 shared connections)
- [Community 355](Community_355.md) (2 shared connections)
- [Community 354](Community_354.md) (2 shared connections)
- [Community 667](Community_667.md) (1 shared connections)
- [Community 733](Community_733.md) (1 shared connections)
- [Community 499](Community_499.md) (1 shared connections)
- [Community 561](Community_561.md) (1 shared connections)

## Source Files

- `aios/core/scheduler.py`
- `tests/test_paperclip_apply.py`
- `tests/test_wakeup_agent.py`

## Audit Trail

- EXTRACTED: 73 (92%)
- INFERRED: 6 (8%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*