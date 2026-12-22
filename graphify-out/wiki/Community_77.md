# Community 77

> 27 nodes · cohesion 0.12

## Key Concepts

- **agent_events.py** (24 connections) — `aios/core/agent_events.py`
- **HookContext** (23 connections) — `aios/core/hooks.py`
- **_parse_redis()** (8 connections) — `aios/tasks/queue.py`
- **register_hooks()** (8 connections) — `aios/core/agent_events.py`
- **test_lifecycle_hooks_publish_org_scoped_events()** (8 connections) — `tests/test_agent_canvas_events.py`
- **init()** (7 connections) — `aios/core/agent_events.py`
- **_parse_redis()** (5 connections) — `aios/tasks/worker.py`
- **_lifecycle_event()** (5 connections) — `aios/core/agent_events.py`
- **_on_agent_end()** (5 connections) — `aios/core/agent_events.py`
- **_on_agent_error()** (5 connections) — `aios/core/agent_events.py`
- **_on_agent_start()** (5 connections) — `aios/core/agent_events.py`
- **_pump()** (3 connections) — `aios/core/agent_events.py`
- **_subscribe()** (3 connections) — `aios/core/agent_events.py`
- **shutdown()** (2 connections) — `aios/core/agent_events.py`
- **_shared()** (2 connections) — `tests/test_orchestrator_routing.py`
- **RedisSettings** (1 connections)
- **RedisSettings** (1 connections)
- **Live agent-activity event bridge for the agent canvas. Turns agent execution…** (1 connections) — `aios/core/agent_events.py`
- **Drain the local queue: publish to redis, or deliver in-process.** (1 connections) — `aios/core/agent_events.py`
- **Receive events published by other processes and fan them out locally.** (1 connections) — `aios/core/agent_events.py`
- **Wire the synchronous lifecycle hooks. Idempotent per process. lifespan can be…** (1 connections) — `aios/core/agent_events.py`
- **Start the pump and, if redis is reachable, the cross-process bridge. Never…** (1 connections) — `aios/core/agent_events.py`
- **Cancel the pump, then the subscriber. Order matters: the subscriber holds a…** (1 connections) — `aios/core/agent_events.py`
- **Mutable context passed through hook chain. Hooks can modify it.** (1 connections) — `aios/core/hooks.py`
- **Parse redis:// URL into RedisSettings — SASL (user:pass) + TLS (rediss://).…** (1 connections) — `aios/tasks/queue.py`
- *... and 2 more nodes in this community*

## Relationships

- [Community 355](Community_355.md) (7 shared connections)
- [Community 56](Community_56.md) (5 shared connections)
- [Community 671](Community_671.md) (4 shared connections)
- [Community 391](Community_391.md) (4 shared connections)
- [Community 216](Community_216.md) (3 shared connections)
- [Community 226](Community_226.md) (3 shared connections)
- [Community 354](Community_354.md) (2 shared connections)
- [Community 40](Community_40.md) (2 shared connections)
- [Community 112](Community_112.md) (2 shared connections)
- [Community 497](Community_497.md) (1 shared connections)
- [Community 338](Community_338.md) (1 shared connections)
- [Community 503](Community_503.md) (1 shared connections)

## Source Files

- `aios/core/agent_events.py`
- `aios/core/hooks.py`
- `aios/tasks/queue.py`
- `aios/tasks/worker.py`
- `tests/test_agent_canvas_events.py`
- `tests/test_orchestrator_routing.py`

## Audit Trail

- EXTRACTED: 68 (83%)
- INFERRED: 14 (17%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*