# Component Decisions

One decision per component group. Vocabulary from directive §18 Phase 0:
KEEP · EVOLVE · CONSOLIDATE · REPLACE · DEPRECATE · REMOVE.

Rules applied:
- No decision removes a capability that has a live caller without a migration path.
- A component marked DEPRECATE must still work until the replacement ships and
  its last caller is migrated.
- Nothing is marked REMOVE unless it has zero production callers **and** its tests
  are deleted in the same change.

Applied 2026-12-05: REMOVE items (`business_loop`, `business_capabilities`, `mcp_business_os`, `business_safety`, `business_approval`, `business_observability`) deleted together with their tests.

---

## 1. Execution core

| Component | Decision | Reason | Dependencies |
|---|---|---|---|
| `core/agent.py::AgentRuntime` | **KEEP** | only real execution loop; tools/memory/HITL already correct. Mission work must call it, not replace it. | — |
| `core/autonomous_agent.py` | **KEEP** | default runtime; Reflexion is adequate. Do not reclaim its role. | — |
| `core/orchestrator.py::TeamOrchestrator` | **KEEP** | conversation routing is a different problem from mission orchestration; keep boundary explicit. | — |
| `core/swarm.py` + `api/swarm.py` | **KEEP (bounded)** | DB coordination board with claim/vote is real; it has no executor, which is fine. Forbid it from becoming a mission engine. | document boundary |
| `core/scheduler.py` | **DEPRECATE** | in-process bookkeeping that promises queuing it does not do; misleading name next to ARQ. Migrate any future use to ARQ jobs. | verify zero callers |
| `core/dispatch.py` | **KEEP** | deterministic job ids + DLQ is exactly the idempotent inbound pattern missions need. | — |
| `core/agent_health.py`, `agent_events.py`, `agent_db.py` | **KEEP** | working infra. | — |

## 2. Mission and task execution

| Component | Decision | Reason | Dependencies |
|---|---|---|---|
| `business_run.py` (`BusinessRun`) | **EVOLVE** → `Mission` | It already has the two hard parts: fail-closed human approval and a plan hash that binds approval to exact steps. Replace its `SharedTask.inputs` persistence with real tables, keep its validation logic. | new migration; API compat shims |
| `api/business_runs.py` | **EVOLVE** | Keep existing routes working as aliases over missions during transition; add mission routes. | Mission domain model |
| `governance/ocp.py::SharedTask` | **KEEP as the execution unit** | Validated transitions + CAS claim + worker dispatch already durable. Missions must not invent a second task machine. | add `mission_id`, real dependency reads |
| `core/shared_task_work.py` | **EVOLVE** | Add mission/task checkpoint fields and outcome capture; keep authority check and CAS claim untouched. | Mission model |
| `core/business_loop.py` | **REMOVE** | In-memory case machine, zero production callers, tests only. Its validated-transition idea is absorbed by the mission state machine. | delete tests with it |
| `core/goal_planner.py` | **EVOLVE (adopt)** | Deterministic objective→plan is the correct default planner; promote it to a production caller instead of letting an LLM freehand the plan. | Mission model, context service |
| `core/business_execution*.py`, `business_idempotency.py` | **EVOLVE** | Strong fail-closed boundary; needs per-tenant/per-mission authorization binding (see §5). | governance |
| `core/business_os.py`, `mcp_business_os.py`, `one_person_os.py` | **DEPRECATE** | Scaffolds with no live business role; `one_person_os` writes directories only. Do not delete until the dashboard caller is replaced. | dashboard Mission/Context screens |
| `core/business_capabilities.py` | **REPLACE** | Static truth matrix that never runs. Replaced by capability-pack contract + runtime capability status. | pack contract |
| `core/business_safety.py`, `business_approval.py`, `business_observability.py`, `business_hitl_policy.py` | **CONSOLIDATE → REMOVE** | Four parallel safety layers not on the live path. Their policies must be folded into the unified approval service before deletion; keep `business_hitl_policy` as the pure category mapping it actually is. | unified approval service |
| `core/business_sdr.py` | **KEEP** | Narrow but real. | — |

## 3. Workflows, events, scheduling

| Component | Decision | Reason |
|---|---|---|
| `core/workflow.py::WorkflowEngine` | **KEEP + EVOLVE** | Best tested DAG executor. Mission tasks may reference a workflow; do not duplicate the DAG. Add run-level lease and resume-on-retry. |
| `api/workflows.py` | **KEEP** | manual resume path is the correct design; make the worker use it. |
| `core/events.py`, `core/dead_letter.py` | **KEEP** | durable bus already has reclaim. Mission triggers consume it. |
| `core/cron_scheduler.py`, worker cron | **KEEP** | proven claim logic; add mission-tick and objective-evaluation ticks. |
| `core/routines.py` | **KEEP (read model)** | Useful reporting surface; never let it write. |
| `core/routine_enforcement.py` | **KEEP** | fail-closed gate, already wired. |

## 4. ICM-X

| Component | Decision | Reason |
|---|---|---|
| `aios/icm/*` | **KEEP, EXTEND** | Correctly scoped as stage contracts, not a runner. Add mission checkpoint integration and artifact versioning; do **not** give it mission authority. |
| `docs/ICM_X_ARCHITECTURE.md` | **CORRECT** | Stale claims about no persistence/migration. |

## 5. Skills and packs

| Component | Decision | Reason |
|---|---|---|
| `core/skills.py`, `governance/skill_lifecycle.py`, `api/skills.py` | **KEEP** | complete lifecycle with founder-gated publication. |
| `core/skill_loader.py` | **KEEP** | file-based project skills are a distinct concept; document the split. |
| `core/agent_pack*.py`, `api/agent_packs.py`, `core/org_pack.py` | **EVOLVE** | solid versioning/CAS/rollback; extend the manifest to carry mission templates, workflow refs, KPI definitions and autonomy policy → Business Capability Pack. |
| `core/org_pack_skills.py` | **KEEP** | governed skill seeding. |

## 6. Governance and approvals

| Component | Decision | Reason |
|---|---|---|
| `core/approval.py` (`ApprovalManager`/`PendingAction`) | **EVOLVE → unified request store** | It is the only durable HITL path used by agents. Become the single `approval_requests` contract; other mechanisms write through it. |
| `core/approval_evidence.py` | **EVOLVE** | already has org/tool/args/fingerprint + CAS consume — this is the right foundation for action-bound approval. |
| `core/action_policy.py` | **KEEP** | fail-closed tool classification. |
| `governance/ocp.py::DecisionRecord` | **KEEP** | founder/organizational decision record; must become an approval *type*, not a separate system. |
| `governance/ocp.py::AuthorityGrant` | **EVOLVE** | enforce `max_decision_level`; add delegation chain semantics. |
| `api/approvals.py`, `api/operator_inbox.py` | **KEEP + EVOLVE** | operator inbox is the right aggregate; feed it from the unified store. |
| `db/rls.py` | **EVOLVE (enable)** | policies exist but are never applied. Fix the ORM session to set org context, then enable on the 18 covered tables. |

## 7. Integrations

| Component | Decision | Reason |
|---|---|---|
| `core/adapters/registry.py` | **KEEP** | fail-closed design is correct; add per-tenant connection + per-decision binding. |
| `adapters/crm_internal` | **KEEP** | only real adapter; used by pilot. |
| 12 stub adapters | **KEEP as stubs, LABEL honest** | do not claim production readiness; implement in priority order (WhatsApp, email, calendar, CRM). |
| `tools/send_email.py`, `tools/send_whatsapp.py` | **CONSOLIDATE into registry** | two side-effect paths with unequal guarantees. Route them through the adapter boundary once real adapters exist. Until then, document the gap. |
| `api/business_execution.py` (`/execute`) | **REPLACE / LOCK DOWN immediately** | any org member can fire any approved adapter. Gate on approval evidence + approver role; or make it internal-only with a signed service token. |
| WhatsApp/Evolution, Slack, Telegram webhooks | **KEEP** | signature verification is fail-closed and correct. |
| `api/billing.py` + Stripe | **KEEP (dormant)** | real code behind `billing_enabled`; keep off until SaaS phase. |

## 8. Data, API, UI

| Component | Decision | Reason |
|---|---|---|
| `db/models.py` + domain models | **KEEP + EXTEND** | 103 tables cover domains; add missions/mission_tasks/approval_requests/objective hierarchy/autonomy policies/capability packs. No new parallel tables for existing concepts. |
| Alembic history | **KEEP + FIX** | single head is good; remove `create_all` from startup in favour of migrations, and add advisory lock in entrypoint. |
| `api/router.py` | **CONSOLIDATE** | move the 8 `main.py` mounts into one registry; remove the shadowed duplicate voice webhook. |
| `dashboard/app.py` | **EVOLVE** | keep Jinja2; add mission control, departments, objectives, approval inbox depth. Do not build a SPA. |
| `core/rag.py`, `second_brain.py`, `curated.py`, `context_manager.py` | **KEEP, COMPOSE** | do not merge; the new business-context service calls them plus typed DB reads, and returns provenance. |
| `core/kpi_instrumentation.py` | **EVOLVE** | wire `record_reading` to real events; add metric-key registry shared by OrgGoal/SalesGoal/KpiTarget. |
| `api/analytics.py` | **KEEP** | broad surface already exists. |
| `goal_planner` / three objective systems | **CONSOLIDATE** | one objective table with parent + metric_key; SalesGoal becomes a typed projection, not a fourth system. |

## 9. Platform foundation

| Component | Decision | Reason |
|---|---|---|
| `core/limits.py` + `PLANS` | **KEEP** | real enforcement; add mission-level budget in the same accounting path. |
| `core/audit.py`, `audit_sink.py` | **KEEP** | hash chain is good; extend to all mission/approval events. |
| `core/log_config.py`, `tracing.py` | **KEEP** | production-grade. |
| `deploy/entrypoint.sh`, `docker-compose.coolify.yml` | **EVOLVE** | add migration advisory lock; separate migrate container/job. |
| `deploy/prometheus/*`, `docs/ONCALL_ALERTING_RUNBOOK.md` | **EVOLVE** | alerting scaffold is not alerting. Out of scope until SaaS phase, but do not claim it works. |
| `core/secrets.py` | **EVOLVE** | require dedicated `encryption_key` in production; gate secret writes to owner/admin. |

---

## Summary counts

| Decision | Count | Components |
|---|---:|---|
| KEEP | 21 | runtime, orchestrator, swarm, dispatch, events, workflows, cron, skills, packs, RAG, limits, audit, logs, webhooks |
| EVOLVE | 14 | BusinessRun→Mission, shared_task_work, goal_planner, execution service, OCP grants, approval store, adapter registry, packs manifest, KPI registry, dashboard, entrypoint, secrets, RLS |
| CONSOLIDATE | 4 | approval systems, side-effect paths, objective systems, router mount points |
| REPLACE | 2 | `business_capabilities.py`, `/api/internal/business-execution/execute` |
| DEPRECATE | 4 | scheduler.py, business_os trio (business_os, mcp_business_os, one_person_os), staging docs |
| REMOVE | 2 | `business_loop.py`; the dead safety layer quartet after policy porting |
