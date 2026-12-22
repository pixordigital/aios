# Approval Management

> 37 nodes · cohesion 0.12

## Key Concepts

- **ApprovalManager** (38 connections) — `aios/core/approval.py`
- **approval.py** (22 connections) — `aios/core/approval.py`
- **test_approval_replay.py** (17 connections) — `tests/test_approval_replay.py`
- **.approve()** (13 connections) — `aios/core/approval.py`
- **_add_action()** (9 connections) — `tests/test_approval_replay.py`
- **test_orphan_approval_replays_allowed_tool_once()** (7 connections) — `tests/test_approval_replay.py`
- **test_reject_never_replays()** (7 connections) — `tests/test_approval_replay.py`
- **asyncio** (7 connections)
- **._replay_orphan()** (6 connections) — `aios/core/approval.py`
- **test_cross_org_and_missing_actor_never_replay()** (6 connections) — `tests/test_approval_replay.py`
- **test_waiter_approval_does_not_replay()** (6 connections) — `tests/test_approval_replay.py`
- **PendingAction** (5 connections) — `aios/core/approval.py`
- **._decide()** (5 connections) — `aios/core/approval.py`
- **.request_approval()** (5 connections) — `aios/core/approval.py`
- **._wait()** (5 connections) — `aios/core/approval.py`
- **._wake_agent_on_decision()** (5 connections) — `aios/core/approval.py`
- **_row()** (5 connections) — `tests/test_approval_replay.py`
- **test_non_allowlisted_tools_never_replay()** (5 connections) — `tests/test_approval_replay.py`
- **test_replay_overwrites_caller_supplied_marker()** (5 connections) — `tests/test_approval_replay.py`
- **test_replay_strips_internal_requested_by()** (5 connections) — `tests/test_approval_replay.py`
- **test_approval_timeout()** (5 connections) — `tests/test_features.py`
- **.reject()** (4 connections) — `aios/core/approval.py`
- **.get_pending()** (3 connections) — `aios/core/approval.py`
- **._write_db_status()** (3 connections) — `aios/core/approval.py`
- **.cancel_expired()** (2 connections) — `aios/core/approval.py`
- *... and 12 more nodes in this community*

## Relationships

- [Community 354](Community_354.md) (8 shared connections)
- [Feature Testing](Feature_Testing.md) (5 shared connections)
- [Community 345](Community_345.md) (3 shared connections)
- [Community 403](Community_403.md) (3 shared connections)
- [Community 438](Community_438.md) (3 shared connections)
- [Community 217](Community_217.md) (3 shared connections)
- [Community 667](Community_667.md) (2 shared connections)
- [Community 112](Community_112.md) (2 shared connections)
- [Community 504](Community_504.md) (2 shared connections)
- [Community 609](Community_609.md) (2 shared connections)
- [Community 109](Community_109.md) (2 shared connections)
- [Community 216](Community_216.md) (2 shared connections)

## Source Files

- `aios/core/approval.py`
- `tests/test_approval_replay.py`
- `tests/test_features.py`

## Audit Trail

- EXTRACTED: 110 (84%)
- INFERRED: 21 (16%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*