# Community 281

> 37 nodes · cohesion 0.07

## Key Concepts

- **_FakePool** (16 connections) — `tests/test_events_bus.py`
- **fake_pool()** (14 connections) — `tests/test_events_bus.py`
- **test_consume_reclaims_entries_abandoned_by_a_dead_consumer()** (9 connections) — `tests/test_events_bus.py`
- **test_consume_dispatches_then_acks()** (7 connections) — `tests/test_events_bus.py`
- **test_consume_drops_poison_payload_without_crashing()** (7 connections) — `tests/test_events_bus.py`
- **test_crm_publish_failure_does_not_break_the_update()** (7 connections) — `tests/test_events_bus.py`
- **test_consume_leaves_failed_dispatch_unacked_for_reclaim()** (6 connections) — `tests/test_events_bus.py`
- **ensure_group()** (5 connections) — `aios/core/events.py`
- **publish_many()** (5 connections) — `aios/core/events.py`
- **test_publish_many_skips_failed_payload_builds()** (5 connections) — `tests/test_events_bus.py`
- **test_publish_writes_flat_string_fields()** (5 connections) — `tests/test_events_bus.py`
- **fake_dispatch()** (3 connections) — `tests/test_events_bus.py`
- **test_ensure_group_is_idempotent()** (3 connections) — `tests/test_events_bus.py`
- **test_publish_returns_none_and_does_not_raise_when_redis_down()** (3 connections) — `tests/test_events_bus.py`
- **dead_pool()** (3 connections) — `tests/test_events_bus.py`
- **.xautoclaim()** (2 connections) — `tests/test_events_bus.py`
- **boom()** (2 connections) — `tests/test_events_bus.py`
- **fake_pool()** (2 connections) — `tests/test_events_bus.py`
- **.__init__()** (1 connections) — `tests/test_events_bus.py`
- **.xack()** (1 connections) — `tests/test_events_bus.py`
- **.xadd()** (1 connections) — `tests/test_events_bus.py`
- **.xgroup_create()** (1 connections) — `tests/test_events_bus.py`
- **.xreadgroup()** (1 connections) — `tests/test_events_bus.py`
- **fake_pool()** (1 connections) — `tests/test_events_bus.py`
- **fake_dispatch()** (1 connections) — `tests/test_events_bus.py`
- *... and 12 more nodes in this community*

## Relationships

- [Community 380](Community_380.md) (20 shared connections)
- [Community 67](Community_67.md) (8 shared connections)
- [Community 198](Community_198.md) (3 shared connections)
- [Community 245](Community_245.md) (1 shared connections)
- [Community 495](Community_495.md) (1 shared connections)
- [Community 109](Community_109.md) (1 shared connections)
- [Community 318](Community_318.md) (1 shared connections)

## Source Files

- `aios/core/events.py`
- `tests/test_events_bus.py`

## Audit Trail

- EXTRACTED: 56 (71%)
- INFERRED: 23 (29%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*