# Existing Component Inventory

Factual inventory at `9417892`. Status vocabulary:
`real` = used in a production path and tested; `partial` = works but incomplete or
opt-in; `scaffold` = code exists, no production caller; `dead` = tests only or
unreferenced; `duplicate` = overlapping responsibility with another component.

Evidence anchors are from `/tmp/opencode/audit/*.md`; every row was re-checked
against the source tree during Phase 0.

---

## 1. Agent runtime and orchestration

| Component | Status | Responsibility | Wired at | Tests |
|---|---|---|---|---|
| `core/agent.py::AgentRuntime` | real | single-agent think/tool/observe loop, memory, hooks, skill injection, HITL tool gate | `orchestrator.py:11-21`, `jobs.py:627`, `shared_task_work.py:156` | `test_autonomous_hitl.py`, `test_agent_icm_model_runtime.py` |
| `core/autonomous_agent.py::AutonomousAgent` | real | ReAct + Reflexion, 3 trials, detached HITL resume | default runtime everywhere | `test_autonomous_hitl.py` |
| `core/orchestrator.py::TeamOrchestrator` | real | conversation routing: supervisor/round-robin/broadcast/semantic/hierarchical | `api/conversations.py:367`, `jobs.py:740` | `test_orchestrator_routing.py`, `test_team_managers.py` |
| `core/swarm.py` + `api/swarm.py` | real (coordination only) | DB task board, claim (`SELECT FOR UPDATE`), vote, idempotent dispatch; **no executor** | `api/router.py:61` | `test_swarm_org_scope.py` |
| `core/scheduler.py` | partial | in-process queue bookkeeping + `AgentInstance` rows; explicitly does not dispatch | — | indirect |
| `core/dispatch.py` | real | inbound → ARQ with deterministic job id + DLQ | `jobs.py` | `test_cron_worker.py` |
| `core/agent_health.py` | real | failure thresholds, Redis status | `jobs.py:733-739` | indirect |
| `core/agent_events.py` | real | live canvas WS/Redis bridge, delivery only | lifespan init | none direct |

## 2. Work and mission execution

| Component | Status | Responsibility | Wired at | Tests |
|---|---|---|---|---|
| `governance/ocp.py` (`SharedTask`, `DecisionRecord`, `OrgGoal`, `Department`, `AuthorityGrant`, `OrgEvent`) | real | organizational records + validated task state machine | `api/ocp.py` | `test_ocp.py`, `test_ocp_api.py` |
| `core/shared_task_work.py` | real | **canonical durable task executor**: authority check, CAS claim, agent run, HITL→blocked, notify | `jobs.py:660`, `api/ocp.py:42` | `test_shared_task_work.py` |
| `core/business_run.py` + `api/business_runs.py` | partial | approved sequential multi-step run over SharedTasks, plan-hash bound, durable side-effect idempotency; **no table, no driver, no parallel, no resume** | `api/router.py:100` | `test_business_runs.py`, `test_business_run_e2e.py` |
| `core/business_execution.py` / `business_execution_service.py` | real | fail-closed controlled side effects + durable idempotency wiring | `api/business_execution.py`, `business_run.py:485` | `test_business_execution_controlled.py` |
| `core/business_idempotency.py` | real | durable side-effect claim (unique insert) | `business_execution_service.py:69-110` | `test_business_execution_controlled.py` |
| `core/business_loop.py` | **dead** | in-memory case state machine | tests only | `test_business_loop.py` |
| `core/goal_planner.py` | **dead in prod** | deterministic `OrgGoal` → `BusinessRunSpec` | tests only | `test_goal_planner.py` |
| `core/business_safety.py`, `business_approval.py`, `business_observability.py`, `business_hitl_policy.py` | **scaffold** | parallel safety/approval/observability stack not on the live path | tests only | 4 test files |
| `core/business_capabilities.py` | **dead** | static capability truth matrix | tests only | `test_business_capabilities.py` |
| `core/business_os.py` | scaffold | knowledge ledger; `load_decisions` unreferenced | `dashboard/app.py:556` (scaffold only) | `test_business_os.py` |
| `core/mcp_business_os.py` | **dead** | allowlisted command runner | none | `test_mcp_business_os.py` |
| `core/one_person_os.py` | scaffold | creates 5 directories + sync | `dashboard/app.py:556-606` | `test_one_person_os.py` |
| `core/business_sdr.py` | real (narrow) | SDR profile doc | `prospecting_agent.py:26` | indirect |

## 3. Workflows, scheduling, events

| Component | Status | Responsibility | Wired at | Tests |
|---|---|---|---|---|
| `core/workflow.py::WorkflowEngine` | real | DAG, parallel fan-out, conditions, retry, timeout, persisted runs, manual resume | `api/workflows.py:494`, `jobs.py:784` | 7 test files |
| `core/cron_scheduler.py` | real | cron trigger claim (conditional UPDATE) → workflow enqueue | `worker.py:256-281` | `test_cron_worker.py` |
| `tasks/jobs.py::FUNCTIONS` | real | 20+ ARQ job types incl. agent, shared task, inbound, event consume, workday, night shift | `worker.py` | `test_worker_registry.py` |
| `core/routines.py` | real (read-only) | routine read model; no writes, no enqueue | `api/routines.py` | `test_routines.py` |
| `core/routine_enforcement.py` | real | fail-closed routine side-effect gate | `jobs.py`, `api/approvals.py` | `test_routines_hitl.py` |
| `core/events.py` | real | durable event bus: publish/consume/reclaim | `jobs.py:851` | `test_events_bus.py` |
| `core/dead_letter.py` | real | DLQ | jobs | indirect |
| `core/autoscaling.py` | real | replica scaling signals | `worker.py` cron | indirect |

## 4. ICM-X

| Component | Status | Responsibility | Wired at |
|---|---|---|---|
| `icm/contracts.py`, `adapter.py`, `enforcement.py`, `checkpoint.py`, `workspace.py`, `team_workspaces.py` | partial (opt-in) | stage manifest, tool deny, budgets, attempt dedupe, workspace layout, context assembly | only workflow nodes carrying `stage_id` (`workflow.py:482-752`) and paid contract (`agent.py:228-283`) |
| `icm/dedupe_model.py` | real | `icm_side_effects` table | migration `icm_side_effect_dedupe.py` |

ICM-X is explicitly **not** a second runner and does **not** own business data
(`docs/ICM_X_ARCHITECTURE.md:80-88`). That boundary is correct and must be kept.

## 5. Skills and packs

| Component | Status | Responsibility |
|---|---|---|
| `core/skills.py::SkillStore` + `api/skills.py` | real | DB skill CRUD, usage counter, content scan, applied into prompts (`agent.py:1416`) |
| `governance/skill_lifecycle.py` | real | validated `draft→…→archived`, founder-gated publish |
| `core/skill_loader.py` | real | separate **file** markdown skill loader (AGENTS.md/CLAUDE.md) |
| `core/agent_pack.py`, `agent_pack_install.py`, `agent_pack_export.py` | real | strict manifest, signed bundle export/install, rollback |
| `api/agent_packs.py` | real | versioned packs, approval-gated CAS activation, rollback |
| `core/org_pack.py` | real | projects a pack into departments/agents/memberships/grants/documents |
| `core/org_pack_skills.py` | real | opt-in governed skill seeding (max 10, content-scanned) |

## 6. Governance, approvals, tenancy

| Component | Status | Responsibility |
|---|---|---|
| `core/approval.py` (`PendingAction`) | real | HITL gate for tool calls; in-memory object + DB status |
| `core/approval_evidence.py` | real | approval evidence records |
| `core/action_policy.py` | real | tool/action policy evaluation |
| `governance/ocp.py` `AuthorityGrant` | real | org grants with expiry; fail-closed for task work |
| `api/ocp.py` decisions | real | `DecisionRecord` approve/reject with human rule |
| `api/approvals.py`, `api/operator_inbox.py` | real | approval list/decide; read-only operator inbox aggregating pending actions, blocked tasks, notifications, DLQ, decisions |
| `governance/security.py`, `api/security.py` | real | security incidents/events |
| `governance/privacy.py`, `privacy_activities`, `privacy_requests` | real | LGPD scaffolding (records, not legal sign-off) |
| `db/rls.py` | scaffold | RLS GUC helpers, **default off** (`config.py:64`) |

## 7. Integrations and channels

| Component | Status | Responsibility |
|---|---|---|
| `core/adapters/registry.py` | real | fail-closed adapter allowlist (`execution_approved_adapters`, default empty) |
| `adapters/crm_internal` | real | only adapter approved in the last pilot |
| `adapters/billing_stripe` | stub | sandbox, no real HTTP |
| WhatsApp/Evolution (`api/whatsapp.py`, `api/evolution_webhook.py`, `core/evolution_api.py`) | real | instance management, guarded outbound state, signature-verified webhook |
| Slack (`api/slack.py`, `slack_webhook.py`, `core/owner_notify.py`) | real | DM delivery when channel configured |
| Telegram (`api/telegram_webhook.py`) | real | incoming update handling |
| Email (`api/email_webhook.py`) | partial | inbound; outbound depends on adapter approval |
| Calendar/Cal.com (`test_cal*`, adapters) | partial | sandbox/stub |
| `core/integrations` outbox/nonces/events | real | durable integration outbox + replay protection |

Exact adapter readiness (real HTTP vs stub) is enumerated in
`ARCHITECTURE_GAP_ANALYSIS.md` §integrations after audit 03.

## 8. Data, API, UI

| Component | Status | Responsibility |
|---|---|---|
| `db/models.py` (75 tables) + domain module models (28) | real | 103 ORM tables across 12 domains; **no `business_runs`/`missions` table** |
| `alembic/versions` (69 files, head `j7k8l9m0n1o2`) | real | single head, but `create_all` on startup makes Alembic advisory (`db/engine.py:71`) |
| `api/router.py` + `main.py:301-314` | real | 427 handlers; 8 modules mount outside `router.py`; one shadowed duplicate route `POST /api/voice/webhook` |
| `dashboard/app.py` | real | 205 routes, 78 renders, simple/pro modes |
| CRM/sales/finance models | real | accounts, contacts, deals, interactions, KPI targets, sales goals/funnels, finance SoR |
| `core/rag.py` | real | ACL-filtered hybrid lexical+vector retrieval over `knowledge_records` |
| `core/second_brain.py` | real | curated document injection |
| `core/context_manager.py` | real | conversation-scoped short-term context |
| `core/curated.py` | real | org/agent `extra_data` knowledge blocks |
| unified business-context service | **absent** | no component assembles goals+tasks+decisions+CRM |
| `core/kpi_instrumentation.py` | scaffold | KPI registry; **no production caller for `record_reading`** |
| `core/metrics.py`, `api/analytics.py` | real | agent/usage metrics, Prometheus |

## 9. Platform foundation

| Component | Status | Responsibility |
|---|---|---|
| `config.py` | real | 60+ flags, fail-closed defaults, `PLANS` quotas |
| `core/limits.py`, `api/billing.py` | real (billing off) | plan limits, usage records, Stripe gated by `billing_enabled=False` |
| `core/audit.py`, `audit_sink.py` | real | hash-chained tamper-evident audit; external WORM sink is a stub |
| `core/log_config.py`, `tracing.py` | real | JSON logs, trace/request ids, OTLP |
| `core/pii.py`, `content_scan.py`, `file_validation.py`, `credential_scope.py` | real | data-handling guards |
| `deploy/prometheus/*`, `docs/ONCALL_ALERTING_RUNBOOK.md` | scaffold | alerting not wired |

## 10. Duplicate or overlapping responsibilities (must be resolved in Phase 1)

1. **Three "multi-agent" surfaces**: `TeamOrchestrator` (chat routing),
   `SwarmTask` (coordination board, no executor), `WorkflowEngine` (DAG).
   Keep all three, but assign explicit ownership and forbid new ones.
2. **Three "safety/approval" stacks**: `approval.py` + `business_execution_service`
   (live) vs `business_safety`/`business_approval`/`business_hitl_policy`/
   `business_observability` (dead). Consolidate to one.
3. **Two "mission-ish" state machines**: `BusinessRun` (live, sequential) vs
   `BusinessLoop` (dead). BusinessRun wins.
4. **Two skill systems**: DB `SkillStore` vs file `SkillLoader`. Different sources,
   both valid — document, do not merge.
5. **Three objective systems**: `OrgGoal`, `SalesGoal`, `KpiTarget` — no shared
   metric key. Must be unified by a metric-key contract, not a new table.
6. **Two planning styles**: `goal_planner` (deterministic, dead) and ReAct
   (live). One must be adopted as the mission planner.
7. **Two workflow-resume paths**: API resume passes state, worker retry does not.
   One must become canonical.
