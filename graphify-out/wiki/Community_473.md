# Community 473

> 21 nodes · cohesion 0.22

## Key Concepts

- **test_slack_interactions.py** (23 connections) — `tests/test_slack_interactions.py`
- **_setup()** (8 connections) — `tests/test_slack_interactions.py`
- **test_slack_button_falls_back_when_queue_down()** (8 connections) — `tests/test_slack_interactions.py`
- **test_slack_approve_button_decides_and_updates_message()** (7 connections) — `tests/test_slack_interactions.py`
- **test_slack_reject_button_decides()** (7 connections) — `tests/test_slack_interactions.py`
- **asyncio** (7 connections)
- **slack_decide_job()** (6 connections) — `aios/tasks/jobs.py`
- **_payload()** (6 connections) — `tests/test_slack_interactions.py`
- **_sign()** (6 connections) — `tests/test_slack_interactions.py`
- **test_slack_button_refuses_bad_signature()** (5 connections) — `tests/test_slack_interactions.py`
- **test_slack_button_refuses_non_founder_clicker()** (5 connections) — `tests/test_slack_interactions.py`
- **_wait_status()** (5 connections) — `tests/test_slack_interactions.py`
- **_fake_enqueue_inline()** (4 connections) — `tests/test_slack_interactions.py`
- **test_approval_manager_writes_naive_decided_at()** (4 connections) — `tests/test_slack_interactions.py`
- **2026-12-10 slack HITL decidido persistido (ARQ) + BUG decided_at tz corrigido DEPLOYED (ef3e935, e2e live OK)** (2 connections) — `pendingwork.md`
- **_boom()** (1 connections) — `tests/test_slack_interactions.py`
- **Slack HITL button decision, persisted via ARQ. Enqueued by the Slack webhook…** (1 connections) — `aios/tasks/jobs.py`
- **Slack native Approve/Deny buttons (block_actions) on founder reports. Gate:…** (1 connections) — `tests/test_slack_interactions.py`
- **Redis unreachable -> in-process background task still decides.** (1 connections) — `tests/test_slack_interactions.py`
- **Regression (live e2e 2026-12-10): tz-aware decided_at into the naive TIMESTAMP…** (1 connections) — `tests/test_slack_interactions.py`
- **Decision runs in a BackgroundTask after the ack; poll briefly.** (1 connections) — `tests/test_slack_interactions.py`

## Relationships

- [Community 217](Community_217.md) (4 shared connections)
- [Community 354](Community_354.md) (3 shared connections)
- [Community 230](Community_230.md) (2 shared connections)
- [Community 40](Community_40.md) (1 shared connections)
- [Community 290](Community_290.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)
- [Community 226](Community_226.md) (1 shared connections)
- [Community 9](Community_9.md) (1 shared connections)
- [Community 615](Community_615.md) (1 shared connections)

## Source Files

- `aios/tasks/jobs.py`
- `pendingwork.md`
- `tests/test_slack_interactions.py`

## Audit Trail

- EXTRACTED: 57 (92%)
- INFERRED: 5 (8%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*