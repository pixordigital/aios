# Implementation Roadmap

Derived from the baseline: AIOS has working primitives and a broken composition
layer. Work is ordered by dependency, not by desirability. No batch starts until
the previous batch's exit criteria are met, except where batches are marked
**parallel-safe** (disjoint files, no shared state).

Complexity scale (single senior engineer, includes tests and docs):
`S` ≈ 1–2 days · `M` ≈ 3–5 days · `L` ≈ 1–2 weeks · `XL` ≈ 2–4 weeks.

---

## Batch 0 — Security and migration integrity (do first)

**Why first:** two of these are live vulnerabilities, not architecture work. They
do not depend on missions and will not be invalidated by the mission model.

| # | Change | Files | Complexity |
|---|---|---|---|
| 0.1 | Lock down `POST /api/internal/business-execution/execute`: require internal service token **or** approval evidence + approver role; reject arbitrary payloads without an approval fingerprint | `aios/api/business_execution.py`, `aios/core/business_execution_service.py`, tests | S |
| 0.2 | Make request sessions set org context; enable RLS on the 18 scaffolded tables behind a flag; keep app filters as defence in depth | `aios/db/backend.py:192`, `aios/db/backends/sqlalchemy_backend.py`, `aios/db/rls.py`, migration `h5i6j7k8l9m0` | M |
| 0.3 | Remove the bare `approved: bool` bypass in `ToolEngine.execute`; require an approval id that is re-verified | `aios/core/tools.py:188-228`, callers, tests | S |
| 0.4 | Gate `PUT /api/org/secrets/{key}` to owner/admin | `aios/api/secrets.py:35-60`, tests | S |
| 0.5 | Migration advisory lock in `deploy/entrypoint.sh`; stop relying on `create_all` for new tables | `deploy/entrypoint.sh`, `aios/db/engine.py:71`, CI | S |

**Migrations:** none for 0.1/0.3/0.4; 0.2 optionally enables existing scaffold.
**Tests:** new/updated `test_tenant_isolation_*`, `test_approval_evidence.py`,
`test_tools.py`, `test_secrets_api.py`, `test_migrations.py`.
**Exit criteria:** `POST /execute` without approval evidence returns 403 in a test;
RLS enabled run passes tenant-isolation suite with a query that omits `org_id`
and is blocked; `ToolEngine.execute(approved=True)` rejects; secrets write by a
non-admin returns 403.

---

## Batch 1 — Mission domain and persistence (Phase 1 + Phase 2 core)

**Parallel-safe with:** Batch 2 (context/objectives) — different modules.
**Blocks:** everything from Batch 3 onward.

| # | Change | Files | Complexity |
|---|---|---|---|
| 1.1 | Typed `Mission` domain: objective, desired outcome, success criteria, priority, origin, trigger, department, owner, risk class, budget, deadline, state, outcome evidence | new `aios/governance/mission.py` | M |
| 1.2 | `MissionTask` / graph: task refs `SharedTask` by FK, explicit `depends_on`, parallel groups, required skills/tools | same module + `db/models.py` | M |
| 1.3 | Persistence: `missions`, `mission_tasks`, `mission_events` (history); add `mission_id` FK to `shared_tasks`; migrate existing `business_run` state out of `inputs` JSON | new Alembic revision; `core/business_run.py` | L |
| 1.4 | Lifecycle state machine: `draft→submitted→evaluating→planned→awaiting_approval→approved→executing→waiting→blocked→replanning→completed/failed/cancelled/expired`; validated transitions, no free-form writes | `governance/mission.py` | M |
| 1.5 | API: create/get/list/cancel/replan over missions; keep old business-run routes as aliases | new `aios/api/missions.py`, `api/router.py` | M |
| 1.6 | Backwards compatibility: `business_run.py` becomes a thin adapter over mission tables; existing tests must keep passing | `core/business_run.py` | M |

**Migrations:** 1 new revision (missions, mission_tasks, mission_events,
`shared_tasks.mission_id`, indexes). Downgrade must drop only what it created.
**Tests:** domain state machine (every legal/illegal transition), persistence
round-trip, API contract, migration up/down, `business_runs` regression suite.
**Exit criteria:** a mission can be created, planned, approved and cancelled
through the API and read back after process restart; no mission state lives in
JSON; existing `test_business_runs.py` and `test_business_run_e2e.py` still pass
unmodified.

---

## Batch 2 — Business context and objectives (Phase 4)

**Parallel-safe with:** Batch 1.
**Feeds:** Batch 1's planner and Batch 5's mission templates.

| # | Change | Files | Complexity |
|---|---|---|---|
| 2.1 | `business_context.build(org_id, purpose)` — read-only aggregator returning typed sections (identity, departments, objectives, customers, open tasks, recent decisions, knowledge hits) each with provenance | new `aios/core/business_context.py` | L |
| 2.2 | Objective hierarchy: `org_goals.parent_id`, `metric_key`, `period`, `owner_department_id`; backfill existing rows with a stable key | migration + `governance/ocp.py` | M |
| 2.3 | Metric-key registry: one namespace used by `OrgGoal`, `SalesGoal`, `KpiTarget`; `SalesGoal` becomes a projection, not a fourth model | `core/kpi_instrumentation.py`, `core/sales_goals.py`, migration | M |
| 2.4 | Wire `record_reading` to real events (mission completed, message sent, deal won) so KPI `current` moves | `kpi_instrumentation.py`, mission events | M |
| 2.5 | Context API: `GET /api/context` scoped by org, used by missions and the dashboard | `api/` new router | S |

**Tests:** provenance present on every section; tenant A cannot see tenant B
context; KPI target transitions; objective rollup; context snapshot stable.
**Exit criteria:** given one org, the service returns a single payload answering
"objectives, owners, open work, recent decisions, relevant knowledge" with a
source anchor per item, and KPI `current` updates from a completed mission.

---

## Batch 3 — Mission orchestrator and durable execution (Phase 2 rest)

**Depends on:** Batch 1 only.

| # | Change | Files | Complexity |
|---|---|---|---|
| 3.1 | `MissionOrchestrator.evaluate/plan/authorize/dispatch/collect/evaluate`; planner = deterministic `goal_planner` first, LLM proposal only behind schema validation | `core/mission_orchestrator.py` | L |
| 3.2 | Driver job `mission_tick` in ARQ; claims a mission row with `UPDATE ... WHERE state='executing' AND lease_expires_at < now()` (CAS lease) | `tasks/jobs.py`, `tasks/worker.py` | M |
| 3.3 | Dependency-aware scheduling: dispatch only tasks whose `depends_on` are terminal; run independent tasks in parallel; record checkpoints after each dispatch and each result | `mission_orchestrator.py`, `shared_task_work.py` | L |
| 3.4 | Resumption: on tick, re-derive runnable tasks from persisted state; no in-memory truth; idempotent dispatch keys `mission:{id}:{task}:{attempt}` | same | M |
| 3.5 | Failure classification (transient/permanent/policy/provider) with bounded retries and `blocked` + owner notify | same, `owner_notify.py` | M |
| 3.6 | Cancellation and timeout: cancel stops dispatch; in-flight tasks marked `cancelled` at next checkpoint | same | S |
| 3.7 | Add run-level lease to `WorkflowEngine` and make worker retry pass resume state | `core/workflow.py`, `api/workflows.py:689`, `jobs.py` | M |
| 3.8 | Bounded replanning: agents propose a new plan; orchestrator accepts only if scope/budget/approval requirements do not increase, else creates an approval request | `mission_orchestrator.py` | M |

**Tests (mandatory, from §19):** mission completes; mission fails and retries
safely; resume after simulated worker death; two workers cannot claim the same
mission or task; duplicate events create no duplicate action; provider failure
does not destroy state; cancellation halts dispatch; budget exhaustion blocks.
**Exit criteria:** a mission survives a killed worker and resumes from persisted
state with no duplicate side effects; parallel independent tasks actually run
concurrently; cancellation is observable.

---

## Batch 4 — Unified governance and autonomy (Phase 3)

**Depends on:** Batch 1 (mission_ref on approvals).

| # | Change | Files | Complexity |
|---|---|---|---|
| 4.1 | Canonical `approval_requests` table: requester, org, mission, task, action type, operation, context, risk, action fingerprint, requested permissions, budget impact, expiry, authority, decision, evidence | migration only (dead `governance/approval_service.py` removed 2026-12-05) | L |
| 4.2 | Adapter/fingerprint binding: approval carries a hash of the exact operation; execution re-verifies and rejects on mismatch; approvals expire | `core/approval_evidence.py`, `business_execution_service.py` | M |
| 4.3 | ~~Port `business_hitl_policy` category mapping~~ DONE 2026-12-05: mapping already lives in `core/action_policy.py`; safety/approval/observability quartet + `business_hitl_policy` deleted | deletions | M |
| 4.4 | Autonomy policy model 0–4 configurable by tenant/department/agent/action category/risk/financial limit, evaluated deterministically at the execution boundary | new `governance/autonomy.py`, migration | L |
| 4.5 | Enforce `AuthorityGrant.max_decision_level`; add delegation depth limit; escalation and revocation | `governance/ocp.py` | M |
| 4.6 | Operator inbox reads only the canonical store; one audit trail | `api/operator_inbox.py`, `api/approvals.py` | M |

**Tests:** expired approval cannot authorize; modified action invalidates; level
0 forbids execution even if adapter is approved; escalation path; grant expiry.
**Exit criteria:** every external side effect in the Revenue Operations path
passes through one approval contract with a verifiable fingerprint and audit row.

---

## Batch 5 — Revenue Operations end-to-end (Phase 5)

**Depends on:** Batches 2, 3, 4.

| # | Change | Files | Complexity |
|---|---|---|---|
| 5.1 | Real adapters in priority order: WhatsApp (route existing Evolution HTTP through the registry), email (SMTP/Resend), calendar, CRM. Each with credentials, health check, retry, idempotency | `core/adapters/*`, `core/evolution_api.py`, tools consolidation | XL |
| 5.2 | Lead event → mission rules: table of tenant-scoped rules (trigger, condition, department, template, priority, dedupe window, policy) consumed by `event_consume_job` | new `governance/event_rules.py`, migration | L |
| 5.3 | Mission templates for the lead lifecycle: qualify, engage, follow-up, appointment, opportunity, retain | data + `org_pack` contract | L |
| 5.4 | CRM sync and interaction recording at each step with outcome evidence | `crm_intelligence`, adapters | M |
| 5.5 | Revenue KPI emission: response time, follow-up completion, appointment booked, conversion, cost per qualified opportunity | `kpi_instrumentation.py`, mission events | M |

**Tests:** the §10.1 scenario with success and failure paths; dedupe of duplicate
lead events; SLA breach trigger.
**Exit criteria:** in a controlled pilot environment with real credentials, a
lead entering the system produces a mission, an approved outbound message, a CRM
interaction, a scheduled follow-up, and updated KPIs — with receipts.

---

## Batch 6 — ICM-X integration and capability packs (Phase 6)

**Depends on:** Batch 3.

- 6.1 Mission stages may reference ICM stage contracts; checkpoints tie to mission tasks. **M**
- 6.2 Artifact versioning + approval bound to artifact version; controlled rerun/invalidation. **M**
- 6.3 Capability-pack manifest: missions + workflows + KPI definitions + autonomy policy + integration requirements + tests. **L**
- 6.4 Install/configure/test/rollback a pack as a unit. **L**

**Exit criteria:** one pack (Automotive Revenue Operations) installs into an
empty org, produces departments/agents/grants/missions/KPIs, passes its own
validation, and runs one mission.

## Batch 7 — Executive experience (Phase 7)

**Depends on:** Batches 3, 4, 5.

- Mission control (running/blocked/waiting, evidence). **M**
- Department views backed by `/api/ocp` (currently zero UI). **M**
- Objective/KPI surface with trend and attribution confidence. **M**
- Approval inbox depth: risk, budget impact, fingerprint, escalation. **S**
- Cost/usage per mission/department/agent. **M**
- Simple mode is the default; technical screens remain in pro mode.

**Exit criteria:** a nontechnical owner can answer "what is at risk, what needs
me, what did we spend" without opening a technical screen.

## Batch 8 — SaaS readiness (Phase 8)

- RLS verified in a deployed DB with a tenant-isolation probe. **L**
- Tenant onboarding, data export/deletion, retention. **L**
- Billing metering → enforced plans; BYOK provider config. **L**
- Backup/restore drill, monitoring/alerting actually wired. **M**
- Hybrid execution interface (customer-side runner contract only, no build). **M**

**Exit criteria:** an independent pilot tenant can be onboarded and operated with
verified isolation and no shared-state leakage.

## Batch 9 — Internal use and commercial validation (Phase 9)

No new architecture. Run the founder's business on it, measure hours saved,
mission success rate, cost per mission, exception rate, approval latency. Then
onboard ≤3 pilot customers. No sales scaling before reliability is demonstrated.

---

## Sequencing summary

```
B0 security ──> (independent, must merge first)
B1 mission domain ──┬──> B3 orchestrator ──┬──> B4 governance ──> B5 revenue ops ──> B7 UI ──> B8 SaaS
B2 context/objectives┘                    └──> B6 packs ───────────────────────────────┘
                                                                          B9 validation
```

B1 and B2 may be developed concurrently because they touch disjoint modules and
meet at a documented interface (`business_context.build` is consumed by the
planner, defined in B2 but stubbed in B1).

## Critical technical risks

| Risk | Impact | Mitigation |
|---|---|---|
| Mission model designed on top of `SharedTask.inputs` again | Recreates the current debt | B1.3 migration is blocking; no mission state in JSON |
| Planner becomes an LLM freehand | Non-deterministic, unauditable plans | deterministic planner first; LLM only proposes validated JSON |
| Two drivers (cron + API) race | Duplicate side effects | single `mission_tick` with CAS lease; API only *requests* a tick |
| Governance refactor breaks the live approval path | Production regressions | port policies before deleting old modules; keep `test_approval_evidence` green throughout |
| Real adapters built on stubs | False "production ready" claims | each adapter ships with a live smoke test and a documented credential requirement |
| RLS enablement breaks queries | Outage | enable per-table behind flag, run isolation + full suite, then flip |
| Entrypoint migrations race | Corrupt schema during deploy | advisory lock in B0; separate migrate step |
| Scope creep into microservices | Cost and complexity | §1.5 stands: modular monolith |

## Deferred product decisions (not resolvable by inspection)

1. **First pilot vertical.** The architecture is vertical-agnostic, but the
   capability pack content depends on one real business. Recommendation:
   automotive/sales-service, matching the existing CRM pilot data.
2. **Commercial packaging of autonomy.** Whether level 3–4 is sold by default or
   gated behind a higher tier is pricing, not engineering.
3. **BYOK priority.** Whether customer-provided LLM keys are required for the
   first pilot or later. Architecture supports both; timing is commercial.

These are recorded, not decided here.

## Immediate next actions

1. ~~Run the full test suite once and record the baseline.~~ Done 2026-12-01:
   2,826 passed / 3 failed / 32 skipped; two failures were test time-bombs
   (fixed), one asyncio isolation flake remains open
   (`test_telegram_channel.py`). See `REPOSITORY_BASELINE.md` §3.
2. Review `REPOSITORY_BASELINE.md`, `EXISTING_COMPONENT_INVENTORY.md`,
   `ARCHITECTURE_GAP_ANALYSIS.md`, `COMPONENT_DECISIONS.md`, and this roadmap.
3. Batch 0 is in progress; Batch 1 (mission domain) starts after Batch 0 is
   verified.
