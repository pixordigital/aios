# Repository Baseline — AIOS

Status: Phase 0, verified by inspection and a scoped test run. Date: 2026-12-01.
Scope: whatever the repository actually contains at commit `9417892` on `main`.
Evidence files: `/tmp/opencode/audit/01_execution.md`, `02_data_api_ui.md`,
`03_security_governance.md`, `04_tests_docs_ops.md`.

> Rule for this document: every claim carries a `path:line` anchor. Anything that
> could not be verified locally is marked **UNVERIFIED**, not "done".

---

## 1. Repository state

| Item | Value | Evidence |
|---|---|---|
| Branch | `main` | `git branch --show-current` |
| HEAD | `9417892` (`docs(pendingwork): prod FK check ...`) | `git log -1` |
| Working tree | clean except `graphify-out/*` (expected; hook-owned) | `git status --short` |
| Python package | `aios/` — 352 `.py` files | `find aios -name '*.py' \| wc -l` |
| Tests | 270 files under `tests/`, ~2,341 test functions | audit 04 §1 |
| Migrations | 69 files in `alembic/versions/`, single head `j7k8l9m0n1o2` | `alembic heads` |
| ORM tables | 103 in code (+5 migration-only) | audit 02 §1 |
| API handlers | 427 across 58 mounted modules | audit 02 §3 |
| Dashboard | 205 routes, 78 HTML renders, Jinja2 | audit 02 §4 |
| Python target | 3.14 (`Dockerfile`, two-stage slim) | `Dockerfile` |

Stack: FastAPI + Jinja2 + SQLAlchemy 2 async + Alembic + PostgreSQL (pgvector) +
Redis + ARQ worker. LLM access is behind a provider abstraction defaulting to
OpenRouter (`aios/config.py:69`). No Neo4j, no Kafka, no Kubernetes, no microservices.

## 2. Production topology (as deployed, not as imagined)

Canonical compose file: `docker-compose.coolify.yml` (CI boots it,
`.github/workflows/ci.yml:70-90`).

| Service | Role |
|---|---|
| `app` | gunicorn, 1 uvicorn worker, `:8777`; API + dashboard + channel pollers + cron (`runtime_role=all`) |
| `worker` | `python -m aios.tasks.worker`, ARQ jobs |
| `postgres` (pgvector 15) | **Evolution schema only** — the AIOS database is external Supabase |
| `redis` | ARQ queue + rate limit + event bus |
| `evolution` | WhatsApp gateway v2.3.7 behind Traefik |
| `otel` | OTLP collector |
| `voice-tts-kokoro` | optional, `profiles: ["voice"]` |

Migrations run from `deploy/entrypoint.sh:53-121` on **every** container start.
Both `app` and `worker` inherit that entrypoint and there is **no advisory lock**:
concurrent migrations are possible during a rolling restart. This is a real,
current risk (audit 04 §5).

Health: `/health/live` (`aios/main.py:902`), `/health/ready`
(DB + migration state + Redis + RAG, `aios/main.py:920`), `/health`.

## 3. Test baseline (executed, full suite)

Full suite sharded 10 ways, 4 concurrent, one SQLite DB per shard
(`/tmp/opencode/audit/run_shards.sh`, results `/tmp/opencode/audit/shards/`).
Three clean full-suite runs recorded:

Run 1 (definitive, post-B0–B9 changes, all 3 failure fixes applied):
Output `/tmp/opencode/audit/shards/shard_*.out`; marker
`/tmp/opencode/audit/ALLDONE` (`ALLDONE 2026-12-03T17:21:41Z`); all 10 shards
`EXIT=0`.

| Result | Count |
|---|---|
| Passed | 2,939 |
| Failed | 0 |
| Skipped | 32 |
| Total | 2,971 |
| Wall time | ~48 min (10 shards, 4 parallel) |

Run 2 (2026-12-03T21:59:11Z, after adding hours-saved KPI helper
`record_mission_hours_saved` + tests, B5.4 spec doc, prod-supabase skill):
Output `/tmp/opencode/audit/shards/shard_*.out`; marker
`/tmp/opencode/audit/ALLDONE`; all 10 shards `EXIT=0`.

Run 2 table:

| Result | Count |
|---|---|
| Passed | 2,940 |
| Failed | 0 |
| Skipped | 32 |
| Total | 2,972 |
| Wall time | ~48 min (10 shards, 4 parallel) |

Run 3 table (final re-run on current working tree, supersedes run 2):

| Result | Count |
|---|---|
| Passed | 2,940 |
| Failed | 0 |
| Skipped | 32 |
| Total | 2,972 |
| Wall time | ~48 min (10 shards, 4 parallel) |

All shards exit 0; no failures, no errors in any shard output.
This definitive run also includes the telegram flake test fix (stub of
`aios.tasks.queue.get_redis_pool` in `test_telegram_poll_loop_survives_a_transport_error`).

Failure history (superseded by the clean run above):
- Two hardcoded-month time bombs (`test_agent_usage_breakdown.py::...aggregates_per_agent`,
  `test_team_usage_breakdown.py::...shared_unassigned_and_foreign_org`) — **test bug**, fixed by deriving the month prefix.
- Telegram order-dependent flake (`test_telegram_channel.py::test_telegram_poll_loop_survives_a_transport_error`) — root cause: test used the module-global cached Redis pool (bound to a previous test's event loop); passes in isolation (8/8), fixed test-side by stubbing `aios.tasks.queue.get_redis_pool` in that test.
- Three post-B9-fix regressions surfaced in the 2026-12-02 run:
  - `test_business_runs.py::test_business_step_executes_once_with_durable_receipt`,
    `test_business_run_e2e.py::test_goal_to_run_e2e_with_receipt_and_replay`: `UnboundLocalError: all_done` in `aios/core/business_run.py` (product bug, fixed: all-done block now records `success=1.0`).
  - `test_operator_inbox_actions.py::test_inbox_approve_and_reject_non_self`: stale assertion (approve consumes replay-tool row; status `consumed`), test updated.
- Scoped re-runs of affected files: `pytest -q tests/test_business_runs.py tests/test_business_run_e2e.py tests/test_operator_inbox_actions.py` → 12 passed; `tests/test_operator_inbox_actions.py` alone → 4 passed.
- B2 trio (`tests/test_business_context.py tests/test_kpi_instrumentation.py tests/test_context_cache.py`) → 14 passed.
- Telegram flake fixed (test-side): `test_telegram_poll_loop_survives_a_transport_error` now stubs `aios.tasks.queue.get_redis_pool`, so it no longer touches the loop-bound cached pool. File alone: 8 passed.

Honest boundaries: "full suite green" claim is valid for this clean run only; no commit/push/deploy was performed by this session.

Run 4 table (2026-12-04, after video CEvIs9y1uog skill-import slice:
`Skill.agent_id` nullable, `SkillStore.create`/`SkillCreate` accept `agent_id=None`,
migration `c20f298909c0` id-preserving skill import + draft agents archived,
new `tests/test_skill_agent_optional.py`):
Output `/tmp/opencode/audit/shards/shard_*.out`; marker
`/tmp/opencode/audit/ALLDONE` (`ALLDONE 2026-12-04T14:07:49Z`); all 10 shards
`EXIT=0`.

Run 4 table:

| Result | Count |
|---|---|
| Passed | 2,942 |
| Failed | 0 |
| Skipped | 32 |
| Total | 2,974 |
| Wall time | ~50 min (10 shards, 4 parallel) |

Run 5 table (2026-12-04T20:52:45Z, after B8 close-out slice: `check_org_limits`
wiring into `create_conversation`, ws conversation creation, voice call,
meetings `_report_conversation`, shared-task `_conversation`,
team-collab `_collab_thread`, `create_business_run`, `ToolEngine.execute`;
`_is_sqlite` raw-session fix; prod arvo RLS on conversations/deal_audit_jobs/messages/products;
new tests `test_create_conversation_denied_when_org_suspended`, `test_is_sqlite_accepts_raw_session_like_object`):
Output `/tmp/opencode/audit/shards/shard_*.out`; marker
`/tmp/opencode/audit/ALLDONE`; all 10 shards `EXIT=0`.

Run 5 table:

| Result | Count |
|---|---|
| Passed | 2,944 |
| Failed | 0 |
| Skipped | 32 |
| Total | 2,976 |
| Wall time | ~50 min (10 shards, 4 parallel) |

## 4. What the repository can actually do today

Verified capabilities (code + tests, not docs):

- **Agent execution**: `AgentRuntime` (`aios/core/agent.py:338,566`) and
  `AutonomousAgent` ReAct/Reflexion (`aios/core/autonomous_agent.py:163`), with
  prompt-injected DB skills (`agent.py:1416`) and a HITL tool gate
  (`agent.py:841-1163`).
- **Conversation routing**: `TeamOrchestrator` with supervisor / round-robin /
  broadcast / semantic / hierarchical strategies (`aios/core/orchestrator.py:128`).
- **Durable single-task execution**: `SharedTask` CAS claim + agent run
  (`aios/core/shared_task_work.py:189-277`), dispatched by
  `aios/api/ocp.py:42` → `run_shared_task_job` (`aios/tasks/jobs.py:660`).
- **Approved multi-step runs**: `BusinessRun` over `SharedTask.inputs`
  (`aios/core/business_run.py:61,206,361`), plan-hash bound, human
  `DecisionRecord` required, durable side-effect idempotency.
- **Deterministic DAG execution**: `WorkflowEngine` with parallel fan-out,
  conditions, per-node retry/timeout, persisted `WorkflowRun`
  (`aios/core/workflow.py:120-422`).
- **ICM-X stage contracts**: budgets, tool deny, attempt dedupe, checkpoints —
  opt-in per workflow node (`aios/icm/*`, `aios/core/workflow.py:482-752`).
- **Skills lifecycle**: validated `draft→…→archived`, founder-gated publish
  (`aios/governance/skill_lifecycle.py:22-37`, `aios/api/skills.py:130`).
- **Agent packs**: versioned, approval-gated activation with CAS and rollback
  (`aios/api/agent_packs.py:264-745`), org projection (`aios/core/org_pack.py:302`).
- **Governance**: OCP departments/members/grants/tasks/goals/decisions/events
  (`aios/governance/ocp.py:41-260`), fail-closed authority check for task work
  (`shared_task_work.py:63`), approval manager for tool calls
  (`aios/core/approval.py:24`).
- **CRM/sales/finance data**: accounts, contacts, deals, interactions, KPI
  targets, sales goals/funnels, finance SoR (audit 02 §1).
- **Integrations**: WhatsApp/Evolution, Slack, Telegram, email webhooks, calendar
  and CRM adapters behind a fail-closed registry
  (`aios/core/adapters/registry.py`, `aios/config.py:230-247`).
- **Observability**: JSON structured logs with trace/request ids, OTel tracing,
  hash-chained audit sink, `/health/ready` depth checks.

## 5. What it cannot do today (the honest gap)

1. **No mission entity.** There is no `missions` table. The nearest thing, a
   business run, lives inside `shared_tasks.inputs["business_run"]`
   (`business_run.py:219-227`). No cross-run history, no objective link table.
2. **No objective→execution driver.** `plan_from_goal` exists
   (`aios/core/goal_planner.py:77`) but has **zero production callers**. Nothing
   turns an objective into a mission automatically.
3. **No parallel or dependency-aware mission execution.** `BusinessRun` is
   strictly sequential (`business_run.py:584`); `SharedTask.dependencies` is data
   that no executor reads (`aios/governance/ocp.py:145`).
4. **No resumption driver.** Business runs only advance on an HTTP call; worker
   retry of a workflow does not pass resume state (`jobs.py` vs
   `api/workflows.py:689`). A crash mid-run leaves work stranded.
5. **No mission-level lease.** Two concurrent `POST /api/business-runs/{id}/run`
   can both create child tasks; only side effects are idempotent
   (`business_run.py:361`).
6. **No unified business context service.** Four disconnected retrieval
   mechanisms; nothing assembles goals + decisions + tasks + CRM into one payload.
7. **No goal hierarchy and no working KPI recording.** `OrgGoal` has no
   `parent_id` (`ocp.py:155-172`); `kpi_instrumentation.record_reading` has no
   production caller (`kpi_instrumentation.py:56`). Three parallel objective
   systems (OrgGoal, SalesGoal, KpiTarget) with no shared metric key.
8. **No autonomy-level model.** Governance is effectively binary
   (approved / not approved); there is no level 0–4 policy in code.
9. **No visible organizational authority.** `/api/ocp` has 27 routes and zero
   dashboard UI (audit 02 §4).
10. **No event→mission rules.** Events reach `proactive_event_job`
    (`jobs.py:864`) which can run an agent, but there is no rule table mapping a
    business event to a mission template, priority, dedupe window and policy.
11. **No real multi-tenant isolation enforcement by default.** Tenancy is row
    `org_id`; RLS exists but is off by default (`aios/config.py:64`,
    `aios/db/rls.py`). Every tenant boundary depends on hand-written filters.
12. **No executable commercial surface.** Billing is off (`config.py:104`), all
    external adapters are unapproved by default (`config.py:230`), and the Stripe
    adapter is a sandbox stub (audit 03).

## 6. Documentation truth

Verified-against-code but **stale** (do not trust, fix in the batch that touches
the area):

| Doc | Problem |
|---|---|
| `docs/BUSINESS_READINESS_STATUS.md` | HEAD and dirty-file counts are from a previous session |
| `docs/ICM_X_ARCHITECTURE.md` | Claims no persistence/migration; checkpoint + `icm_side_effect_dedupe` now exist |
| `PRODUCTION_READINESS_REPORT.md` | 2026-09-08 snapshot; test count and migration head outdated |

Accurate today: `docs/AIOS_OPERATING_MODEL.md`, `docs/OCP.md`,
`docs/business-os-scope-limits.md`, `docs/BUSINESS_RUN_PLAYBOOK.md`,
`docs/SECURITY_*.md`, `docs/SLO_SLI.md` (which itself states alerting is a
scaffold).

## 7. Baseline verdict

AIOS is a working **agent platform with a governance control plane**, not yet a
business operating system. The durable primitives that a BusinessOS needs —
authenticated agents, a validated task state machine, an approval record, a
fail-closed side-effect boundary, a DAG runner, a skill/pack lifecycle, and a
real CRM dataset — exist and are tested in isolation. What is missing is the
layer that composes them: persistent missions, objective linkage, dependency-aware
execution, resumption, unified context, and unified governance.

This matches §1.2: preserve the primitives, build the composition layer.
