# Community 380

> 61 nodes · cohesion 0.07

## Key Concepts

- **test_events_bus.py** (82 connections) — `tests/test_events_bus.py`
- **dispatch_event()** (28 connections) — `aios/core/events.py`
- **_mk_agent()** (22 connections) — `tests/test_events_bus.py`
- **_org()** (22 connections) — `tests/test_events_bus.py`
- **_DedupePool** (12 connections) — `tests/test_events_bus.py`
- **test_duplicate_event_is_dispatched_only_once()** (11 connections) — `tests/test_events_bus.py`
- **test_failed_enqueue_releases_the_claim_so_a_retry_still_delivers()** (11 connections) — `tests/test_events_bus.py`
- **test_partial_failure_retries_only_the_missed_subscriber()** (11 connections) — `tests/test_events_bus.py`
- **test_successful_dispatch_keeps_the_claim()** (10 connections) — `tests/test_events_bus.py`
- **test_dedupe_fails_open_when_redis_is_unreachable()** (9 connections) — `tests/test_events_bus.py`
- **test_dispatch_respects_dispatch_policy_when_enabled()** (9 connections) — `tests/test_events_bus.py`
- **test_dispatch_suppressed_by_tenant_event_rule()** (9 connections) — `tests/test_events_bus.py`
- **test_partial_failure_releases_only_the_failed_agents_claim()** (9 connections) — `tests/test_events_bus.py`
- **test_proactive_event_job_runs_agent_and_republishes_result()** (9 connections) — `tests/test_events_bus.py`
- **test_unkeyed_events_are_not_collapsed_together()** (9 connections) — `tests/test_events_bus.py`
- **.to_dict()** (8 connections) — `aios/core/events.py`
- **test_different_deals_are_not_suppressed()** (8 connections) — `tests/test_events_bus.py`
- **test_dispatch_skips_actor_on_own_stage_change()** (8 connections) — `tests/test_events_bus.py`
- **_noop()** (7 connections) — `tests/test_events_bus.py`
- **test_proactive_event_job_skips_unsubscribed_agent()** (7 connections) — `tests/test_events_bus.py`
- **test_dispatch_is_silent_when_nobody_subscribes()** (6 connections) — `tests/test_events_bus.py`
- **test_dispatch_only_targets_subscribed_agents_in_same_org()** (6 connections) — `tests/test_events_bus.py`
- **test_dispatch_reaches_wildcard_subscriber()** (6 connections) — `tests/test_events_bus.py`
- **test_dispatch_survives_one_bad_subscriber()** (6 connections) — `tests/test_events_bus.py`
- **test_proactive_event_job_rejects_agent_from_another_org()** (6 connections) — `tests/test_events_bus.py`
- *... and 36 more nodes in this community*

## Relationships

- [Community 67](Community_67.md) (37 shared connections)
- [Community 281](Community_281.md) (20 shared connections)
- [Community 500](Community_500.md) (14 shared connections)
- [Community 238](Community_238.md) (9 shared connections)
- [Community 9](Community_9.md) (6 shared connections)
- [Community 557](Community_557.md) (3 shared connections)
- [Community 318](Community_318.md) (3 shared connections)
- [Community 21](Community_21.md) (3 shared connections)
- [Community 495](Community_495.md) (2 shared connections)
- [Community 658](Community_658.md) (2 shared connections)
- [Community 1](Community_1.md) (2 shared connections)
- [Community 728](Community_728.md) (2 shared connections)

## Source Files

- `aios/core/events.py`
- `tests/test_events_bus.py`

## Audit Trail

- EXTRACTED: 218 (89%)
- INFERRED: 27 (11%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*