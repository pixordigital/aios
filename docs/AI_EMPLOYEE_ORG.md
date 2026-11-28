# AI employee org — setup and honest boundaries

Model: the human is the coordinator/owner. Agents are role-bound employees. A
task outside an agent's scope goes back to the human via `notify_human` / HITL.
This document records what is enforced in code and what still needs human setup.

## What is implemented

- **OCP registry** (`aios/governance/ocp.py`): departments, human/agent
  membership with titles and manager flags, time-bounded authority grants,
  shared tasks with a closed state machine, goals, decisions, append-only org
  events. LLMs propose; deterministic code owns transitions.
- **Task work loop** (`aios/core/shared_task_work.py` + `run_shared_task_job`):
  a `ready` task owned by an active agent is atomically claimed (`ready` →
  `in_progress`), the objective is handed to the agent's existing runtime
  (`AutonomousAgent`, HITL intact), and the result lands in the task's
  `inputs.ocp_last_run` plus a Conversation thread.
  - success → `review` (human coordinator reviews the deliverable)
  - HITL or agent failure → `blocked` + owner notification (`blocker`, ack tracked)
  - no active agent or no valid `task:transition` grant → `blocked`-equivalent
    report to the owner; the task stays `ready` for reassignment
- **Dispatch** (`aios/api/ocp.py`): `POST /api/ocp/tasks/{id}/run`, plus automatic
  enqueue on `POST /api/ocp/tasks/{id}/transition` to `ready`. Queues through
  ARQ via `enqueue_task` (no-op when Redis is down).
- **Escalation to you**: `notify_human` tool + `owner_notify.deliver_owner`
  (Slack 1:1 DM, Telegram fallback, unacked escalation job).

## Setup (one-time, human)

1. Seed agents/teams: `python3 scripts/seed_internal_teams.py` (plus Slack env
   vars if channel wiring is wanted).
2. Wire your 1:1 DM for escalation: `python3 scripts/wire_owner_dm.py --org-id
   <uuid> --channel "<label>" --slack-user-id U...` (dry-run, then `--apply`).
   Without this, `notify_human` cannot reach you.
3. Wire the org layer:
   `python3 scripts/seed_ai_org.py --org-slug <slug> --user-id <founder-uuid>`
   (dry-run), then `--apply`. This creates OCP departments, agent/human
   membership, `task:transition`/`task:create`/`decision:propose` grants for
   agents (level 1 only), a coordinator grant for you, adds `notify_human` to
   agent tools, and turns on OCP `strict_default_deny`.
4. Create a task with `owner_type="agent"` (or a responsible department with an
   active agent member), move it to `ready` via the transition endpoint. The
   worker picks it up; review or escalation lands back to you.

Grant expiry: pass `--grant-days N` for time-bounded authority (default: no
expiry). Revocation remains available through `DELETE /api/ocp/grants/{id}`.

## Author your own org from one file

`examples/org_pack.example.json` is the template. Define departments, agent
employees (role/title/prompt/tools/grant level), and shared company documents.
Apply it with:

```
python3 scripts/apply_org_pack.py --file my_org.json          # dry-run
python3 scripts/apply_org_pack.py --file my_org.json --apply
```

What it does: creates missing agents as `active`, adds `notify_human` + HITL,
creates OCP departments/memberships/employee grants + coordinator grant, turns
on `strict_default_deny`, and upserts curated context documents. Re-running is
idempotent by name/slug/content hash. Existing prompts are never overwritten.

How context reaches work: `aios/core/shared_task_work.py` injects agent-scoped
and org-scoped documents into the task instruction before the agent runs.
Agent-scoped docs win on duplicate content.

## Boundaries / still human-gated

- **Not unattended.** External side effects (payment, CRM writeback, email,
  WhatsApp, calendar, fulfillment) still need real credentials, approved
  adapters, and HITL approval. See `docs/business-os-scope-limits.md`.
- **No unified approval inbox.** `PendingAction` (tool HITL) and `DecisionRecord`
  (Founder decisions) remain separate; OCP only bridges refs for observability.
  You still watch approvals, blocked tasks, owner DMs, and the DLQ.
- **No generic task backlog sweep.** Dispatch is triggered on transition to
  `ready` or by explicit `/run`; a task inserted directly as `ready` outside the
  API needs the `/run` call.
- **No E2E proof yet.** No verified multi-day pilot with real data and receipts.
- **Legal/privacy sign-off, provider credentials, Slack/Telegram tokens, RLS and
  restore-drill evidence are human gates.** Do not claim full automation before
  they are closed.

Truth rule: numbers and capabilities here reflect code at this revision; do not
promise live external business side effects that are still `not_configured`.
