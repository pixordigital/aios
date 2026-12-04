# Architecture Gap Analysis

Maps the target BusinessOS architecture (directive §3, layers A–F) onto components
that actually exist at `9417892`. "Gap" means: no component owns this
responsibility today, or the owner is not on a production path.

Legend: ✅ exists and is wired · 🟡 partial / opt-in · ❌ absent.

---

## Layer A — Business Experience

| Requirement | Actual | Verdict |
|---|---|---|
| Executive command center | `/dashboard` (`dashboard.html`, `simple_home.html`) aggregates agents/conversations, not objectives/missions/outcomes | 🟡 wrong focus |
| Business assistant | conversation UI over `TeamOrchestrator` | 🟡 |
| Mission control | ❌ no mission concept, no screen | ❌ |
| AI workforce view | `/dashboard/agents`, `/teams`, `/teams/map` — technical views | 🟡 |
| Department dashboards | ❌ `/api/ocp` has 27 routes and **zero** HTML surface | ❌ |
| Business intelligence | `/dashboard/analytics` + 28 analytics routes; KPI targets API only | 🟡 |
| Approval inbox | `/dashboard/approvals` + `/api/operator-inbox` (read-only aggregate) | ✅ partial |
| Integration management | `/dashboard/connectors`, `/dashboard/channels`, `/api/integrations` | ✅ |
| Tenant admin | `/dashboard/admin/*` (orgs, fleet, DLQ, backup) | ✅ |

**Gap A1**: the owner-facing shell exists but exposes platform internals
(agents, prompts, teams) rather than objectives, missions, exceptions and cost.
Required: mission control + department views + objective/KPI surface inside
simple mode.

## Layer B — Business Intelligence and Context

| Requirement | Actual | Verdict |
|---|---|---|
| Business profile / services / pricing | `Organization.extra_data`, `org_settings`, curated blocks — untyped JSON | 🟡 |
| Objectives | `OrgGoal` (no parent, no history) + `SalesGoal` + `KpiTarget` | 🟡 three systems |
| Departments / employees | OCP `Department`, `DepartmentMember` | ✅ |
| Customers / leads / opportunities | CRM accounts, contacts, deals, interactions, leads, funnels | ✅ |
| Revenue / financial | Finance SoR (contracts, invoices, payments, ledger) | ✅ |
| Processes / SOPs | `knowledge_records` + curated docs; no SOP entity | 🟡 |
| Historical interactions | `messages`, `crm_interactions` | ✅ |
| Performance indicators | `agent_metrics`, `usage_records`, `kpi_targets` — no live recorder | 🟡 |
| Operational events | `org_events`, integration `events`/outbox | ✅ |
| Organizational knowledge | `rag.py` (ACL hybrid search), `second_brain.py`, curated | 🟡 fragmented |
| Unified context retrieval with provenance | ❌ no service assembles goals+tasks+decisions+CRM+knowledge | ❌ |
| Provenance on every context item | partial: `knowledge_records` yes; `extra_data` blocks no | 🟡 |

**Gap B1**: no `BusinessContext` service. Agents get conversation history plus
whatever fits in a prompt; they cannot answer "what is our target, who owns it,
what is blocking it, what did we promise this customer".
**Gap B2**: no objective hierarchy and no KPI metric-key contract, so outcome
attribution is impossible to compute reliably.

## Layer C — Mission and Organizational Control

| Requirement | Actual | Verdict |
|---|---|---|
| Organizational authority (departments, roles, grants, delegation, expiry) | OCP (`governance/ocp.py:41-430`) — real, fail-closed, expiry/revocation enforced | ✅ |
| Delegation chains | `granted_by` only, no multi-hop, `max_decision_level` stored but ignored | 🟡 |
| Shared tasks | `SharedTask` + validated transitions + CAS claim + worker | ✅ |
| Missions (objective, plan, tasks, dependencies, state, history, outcome) | ❌ no table; `SharedTask.inputs["business_run"]` | ❌ |
| Mission lifecycle states | ❌ `BusinessRun` uses `new→…→review`, no draft/blocked/replanning/expired | ❌ |
| Mission driver / scheduler | ❌ runs only on HTTP `POST /run`; no worker job | ❌ |
| Dependency-aware execution | ❌ `SharedTask.dependencies` never read | ❌ |
| Parallel task execution inside a mission | ❌ `BusinessRun` sequential | ❌ |
| Mission lease / single-flight | ❌ no lock on `advance_business_run` | ❌ |
| Resumption after crash | ❌ no checkpoint resume driver | ❌ |
| Bounded replanning | ❌ absent | ❌ |
| Objective → mission link | ❌ `OrgGoal` read by `goal_planner` (dead) only | ❌ |
| Event → mission rules | ❌ events reach an agent job, not a mission rule engine | ❌ |

**Gap C1 (largest)**: "mission" is a JSON blob in a task row. There is no
entity, no lifecycle, no driver, no graph, no lease, no history. Every higher
layer (missions UI, outcome attribution, autonomy, capability packs) depends on
fixing exactly this one thing. This is Phase 2's whole job and must not be
parallelised with other execution work.

## Layer D — AI Workforce and Expertise

| Requirement | Actual | Verdict |
|---|---|---|
| Agent runtime | `AgentRuntime` + `AutonomousAgent` | ✅ |
| Team orchestration | `TeamOrchestrator` (5 strategies) + `SwarmTask` board | ✅ |
| Skills registry + lifecycle | `SkillStore` + `skill_lifecycle` (validated, founder-gated) | ✅ |
| Reusable expertise vs execution identity | separated in code (`skills.py` vs `agents`) | ✅ |
| Agent packs | versioned, approval-gated, rollback, org projection | ✅ |
| Business capability packs | `business_capabilities.py` is a **static dead matrix**; `org_pack` projects structure only | 🟡 foundation only |
| ICM-X contracts | stage manifest, budgets, tool deny, attempt dedupe — opt-in | 🟡 |
| Memory | `memories`, `agent_knowledge`, `agent_learnings`, `agent_reflections` | ✅ |
| Model intelligence | `model_select.py`, `model_registry`, `api/model_intelligence.py` | ✅ |

**Gap D1**: packs install *structure* (departments, agents, grants, docs) but no
versioned bundle of mission templates + workflows + policies + KPIs, so a
"Revenue Operations pack" cannot be installed and validated as a unit.
**Gap D2**: ICM-X is not integrated with missions (it hangs off workflow nodes).

## Layer E — Execution Infrastructure

| Requirement | Actual | Verdict |
|---|---|---|
| Workflow engine | `WorkflowEngine` DAG, parallel, conditions, retry, timeout | ✅ |
| Event bus | `events.py` durable publish/consume/reclaim | ✅ |
| Background jobs | ARQ `FUNCTIONS` (20+ job types) | ✅ |
| Tool registry | `ToolEngine` + `action_policy` + SSRF/sandbox guards | ✅ |
| Integration gateway | adapter registry fail-closed; **all 13 adapters are stubs except `crm_internal`** | 🟡 |
| Real channels outside registry | `send_email` SMTP, `send_whatsapp` Evolution — bypass registry | ❌ inconsistency |
| Scheduling | worker cron + `cron_scheduler` claim | ✅ |
| Durable execution / retries | ARQ retry + DLQ (whole-job), CAS claims in places | 🟡 |
| Idempotency | durable `business_idempotency_records`, fail-closed | ✅ |
| Mission-level lease | ❌ | ❌ |
| Worker retry with resume | ❌ workflow retry restarts from scratch | ❌ |

**Gap E1**: two side-effect paths with different guarantees (adapter registry vs
raw tools). Revenue Operations needs one.
**Gap E2**: no per-tenant integration credential lifecycle with health checks,
rate limits, and connection status exposed as a first-class object.

## Layer F — Platform Foundation

| Requirement | Actual | Verdict |
|---|---|---|
| PostgreSQL authoritative | ✅ (single `aios` schema) | ✅ |
| Migration discipline | ❌ `create_all` on startup + Alembic advisory; column drift proven | ❌ |
| Redis/ARQ | ✅ | ✅ |
| Tenant isolation | ❌ app-level `org_id` filters only; RLS off and request sessions never set org context | ❌ |
| AuthN/AuthZ | JWT + memberships + grants; password login untested in prod | 🟡 |
| Secrets | Fernet, no plaintext fallback; keys derived from JWT secret by default | 🟡 |
| Observability | JSON logs, trace ids, OTel, health/ready; alerting is a scaffold | 🟡 |
| Audit | hash-chained tamper-evident sink; external WORM is a stub | 🟡 |
| Billing / usage metering | metering real, billing dormant (`billing_enabled=False`) | 🟡 |
| Rate limiting | slowapi middleware | ✅ |

---

## Critical gaps, ranked by business consequence

| # | Gap | Blocks | Severity |
|---|---|---|---|
| 1 | No mission entity / lifecycle / driver | Mission control, outcome attribution, autonomy, packs, everything in §4 | **critical** |
| 2 | RLS off + request sessions without org context | Any credible multi-tenant SaaS claim (§12) | **critical** |
| 3 | `/api/internal/business-execution/execute` lets any org member fire any approved side effect | Security (§13) | **critical** |
| 4 | Approval systems not unified; approval not bound to adapter rail | Governance (§6) | high |
| 5 | No unified business-context service | Agent quality, missions (§7) | high |
| 6 | No objective hierarchy / KPI metric key / live KPI recorder | Outcome attribution (§15) | high |
| 7 | All adapters are stubs except internal CRM | Revenue Operations E2E (§10, §11) | high |
| 8 | No autonomy-level policy (0–4) | Commercial positioning (§6.1) | medium |
| 9 | No mission/department UI | Executive experience (§16) | medium |
| 10 | Migrations advisory (`create_all`) | Safe schema evolution | medium |
| 11 | No capability-pack contract (templates+workflows+policies+KPI) | Commercial packaging (§9.1) | medium |
| 12 | Prompt-injection defense is storage-only | Untrusted-content agents (§13) | medium |

---

## Mapping: target layer → canonical owner after transformation

| Layer | Canonical owner | Built from |
|---|---|---|
| A Experience | `dashboard/app.py` + new mission/objective/department templates | existing Jinja2 shell |
| B Context | new `aios/core/business_context.py` (read-only aggregator) + `org_goals` with hierarchy + metric-key registry | OCP, CRM, finance, RAG |
| C Mission/org control | new `aios/governance/mission.py` + `aios/core/mission_orchestrator.py`; OCP stays sole authority | `BusinessRun` evolved, `SharedTask` as execution unit |
| D Workforce | `core/agent.py`, `core/orchestrator.py`, `core/skills.py`, `core/org_pack.py` | unchanged, extended |
| E Execution infra | `core/workflow.py`, `core/events.py`, `tasks/jobs.py`, `core/adapters/registry.py` | hardened, one side-effect path |
| F Foundation | `db/`, `config.py`, `core/limits.py`, `core/audit_sink.py` | RLS enforcement + migration discipline |

**Explicitly rejected** (per §1.5 and §22): Neo4j, Kafka, Kubernetes,
microservices, a second mission engine, a second organizational authority, a new
frontend framework, a second context store.

## Sequencing constraint (why phases cannot run in parallel)

```
F(tenancy hotfix) ──┐
                    ├─> C1 mission core ──> C2 mission driver ──> governance binding
B(context) ─────────┘                              │
                                                   ├─> E(integration hardening) ──> Revenue Ops E2E
D(pack contract) ──────────────────────────────────┘
                                                   └─> A(mission UI) ──> SaaS validation
```

Missions are the join point. Context feeds planning, governance gates the
driver, integration performs the side effects, UI reads the result. Any parallel
implementation of the same responsibility creates the duplicate-engine failure
the directive prohibits. What *can* run in parallel is work that touches disjoint
files and has no dependency on mission state: tenancy/security hotfixes, migration
discipline, business-context read service, capability-pack *contract*, and
transactional-email adapter — as long as each is merged behind the interfaces
defined here.
