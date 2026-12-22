# Community 112

> 43 nodes · cohesion 0.09

## Key Concepts

- **WSManager** (22 connections) — `aios/core/ws_manager.py`
- **test_ws_org_scope.py** (12 connections) — `tests/test_ws_org_scope.py`
- **._deliver_local()** (10 connections) — `aios/core/ws_manager.py`
- **FakeWS** (8 connections) — `tests/test_agent_canvas_events.py`
- **.register()** (8 connections) — `aios/core/ws_manager.py`
- **test_dead_socket_is_unregistered()** (8 connections) — `tests/test_ws_org_scope.py`
- **asyncio** (8 connections)
- **_client()** (7 connections) — `tests/test_ws_org_scope.py`
- **test_approval_requested_is_org_scoped()** (7 connections) — `tests/test_agent_canvas_events.py`
- **test_dead_socket_is_evicted()** (7 connections) — `tests/test_agent_canvas_events.py`
- **test_deliver_drops_event_for_other_org()** (7 connections) — `tests/test_agent_canvas_events.py`
- **test_deliver_without_org_id_reaches_no_clients()** (7 connections) — `tests/test_agent_canvas_events.py`
- **test_broadcast_is_sync_safe_and_bounded()** (6 connections) — `tests/test_agent_canvas_events.py`
- **test_org_event_does_not_reach_unattributed_client()** (6 connections) — `tests/test_ws_org_scope.py`
- **test_org_less_event_reaches_nobody()** (6 connections) — `tests/test_ws_org_scope.py`
- **FakeWS** (5 connections) — `tests/test_ws_org_scope.py`
- **test_org_event_reaches_only_its_own_org()** (5 connections) — `tests/test_ws_org_scope.py`
- **asyncio** (5 connections)
- **.broadcast()** (4 connections) — `aios/core/ws_manager.py`
- **test_approval_requested_carries_org_id()** (4 connections) — `tests/test_ws_org_scope.py`
- **.client_count()** (3 connections) — `aios/core/ws_manager.py`
- **.queue()** (2 connections) — `aios/core/ws_manager.py`
- **.unregister()** (2 connections) — `aios/core/ws_manager.py`
- **Any** (2 connections)
- **.__init__()** (1 connections) — `aios/core/ws_manager.py`
- *... and 18 more nodes in this community*

## Relationships

- [Community 56](Community_56.md) (10 shared connections)
- [Community 77](Community_77.md) (2 shared connections)
- [Community 226](Community_226.md) (2 shared connections)
- [Approval Management](Approval_Management.md) (2 shared connections)
- [Community 671](Community_671.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `aios/core/ws_manager.py`
- `tests/test_agent_canvas_events.py`
- `tests/test_ws_org_scope.py`

## Audit Trail

- EXTRACTED: 78 (79%)
- INFERRED: 21 (21%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*