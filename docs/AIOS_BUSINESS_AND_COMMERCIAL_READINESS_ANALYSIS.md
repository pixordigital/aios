# AIOS: Business Use and Commercial Readiness Analysis

**Audit date:** 2026-12-23
**Scope:** Repository evidence and open-work handoff only. This is not a live production audit; no deployment, customer tenant, provider credential, production database, or commercial workflow was exercised during this review.

## Executive assessment

AIOS has a substantial set of real foundations: tenant-aware agents and channels, CRM records and work queues, an owner-facing “Painel da Empresa,” approval controls, OCP departments/goals/tasks/decisions, persisted missions, a mission worker, usage limits, and a managed-service provisioning path. It is materially more than a chatbot demo.

The most important remaining problem is **business-loop closure**. AIOS can represent goals and work, run agent-owned tasks, surface operator queues, and record some mission outcomes. Yet the standard goal planner produces internal agent deliverables, business tasks still stop at the controlled-adapter boundary, and lead lifecycle templates are not wired to real event builders. The repo does not yet prove that a real lead/customer case reliably enters the product, is worked through the complete process, updates the system of record, and produces trustworthy outcome reporting.

This gives two distinct conclusions:

1. **For running Pixor/the owner’s business:** AIOS can act as an operator workbench and supervised employee layer today, once the owner-specific setup and production retests in `pendingwork.md` are complete. It should not yet be treated as an unattended general manager. The owner still needs a compact, reliable operating cadence around leads, client delivery, approvals, and financial visibility.
2. **For selling to other businesses:** the repo already supports a plausible **managed-service pilot** model. It does not yet demonstrate readiness for a broad self-service SaaS or enterprise software claim. The managed-service docs explicitly choose operator-led onboarding, manual invoicing, BYOK, no self-service funnel, and no white-label for the first customers (`docs/MANAGED_SERVICE.md`).

The near-term recommendation is to sell **one narrow, measurable managed workflow** after a real end-to-end pilot has receipts and outcome evidence. Keep the product claim specific to that workflow. Do not sell “AI runs your whole business” or claim unattended autonomy from the current evidence.

## What AIOS already has

| Area | Evidence in the current code | Practical value today |
|---|---|---|
| Owner cockpit | `/dashboard` builds CRM pipeline, win/loss, revenue-goal progress, costs, approvals, handovers, unanswered questions, follow-ups, mission work, and plan usage. Simple mode renders `Painel da Empresa` (`aios/dashboard/app.py`, especially `dashboard_home`). | A useful operator view exists. It can help the owner see what needs attention, although it is not yet a complete business operating system. |
| Agent workforce | Agent/department/team setup, agent tool policy, OCP membership and task state, owner notification and review paths. `docs/AI_EMPLOYEE_ORG.md` describes the intended human-coordinator model. | Internal research, drafting, qualification, summarization, and bounded operational work can be assigned and reviewed. |
| Business context | `aios/core/business_context.py` assembles org identity, departments, goals, customers, open tasks, recent decisions, and knowledge hits; `/api/context` validates membership. | A deterministic, source-backed context layer exists for business work. Knowledge matching is a bounded lexical scan, so it is not yet a robust company-wide decision memory. |
| Mission execution | Persisted Mission/MissionTask/MissionEvent records, dependency-aware dispatch, worker ticking, bounded verification retries, budget/deadline checks, cancellation, and mission KPI hooks exist (`aios/governance/mission.py`, `aios/core/mission_orchestrator.py`, `aios/tasks/jobs.py`). | Long-running supervised work can survive process boundaries and expose progress, unlike a single chat turn. |
| CRM and sales operations | Internal CRM accounts, contacts, deals, timeline/health and work-queue features; CRM import review/approval; lead intelligence/acquisition APIs; sales goal progress. | The product can hold and prioritize sales data, and can support lead qualification and follow-up work when configured. |
| Guardrails | Central action classification, HITL, approval evidence, controlled business execution, idempotency, adapter registry, org-scoped APIs, and plan enforcement. | Risky actions can fail closed and require named human review. This is a credible foundation for supervised automation. |
| Limits and cost controls | `PLANS` in `aios/config.py` and checks in `aios/core/limits.py` are the source of truth. Plan limits include agents, teams, messages, tokens, cost ceilings, channels, Evolution instances, and meeting minutes. | Usage can be bounded. Product and sales materials must use these actual limits only. |
| Managed deployment path | `scripts/provision_managed_org.py`, `docs/MANAGED_SERVICE.md`, runbooks, backup scripts, health endpoints, and admin fleet/DLQ screens. | A founder-operated service can provision and support early clients without first building a full self-service SaaS funnel. |

## The gaps that matter most

### P0 — Make AIOS reliably useful to its owner

**1. Close and prove one real operating loop.** The current goal planner (`aios/core/goal_planner.py`) creates up to three agent steps from existing departments and goals. It does not invent external actions. In `MissionOrchestrator.dispatch`, `kind == "business"` is explicitly blocked until controlled adapter execution is integrated. The lead lifecycle templates (`aios/core/mission_templates.py`) describe qualify, engage, follow-up, appointment, opportunity, and retain, but `aios/core/event_task_materialization.py` currently has an empty `EVENT_TASK_BUILDERS` registry. The normal event path instead dispatches subscribed agents. These are honest safety boundaries, but they leave the product without a proven lead-to-outcome loop.

Choose one owner workflow (recommended: inbound lead → qualification → owner review → approved response/follow-up → CRM outcome → weekly conversion report). Connect each stage to a real source of truth, make the approval point visible, and record receipts/outcomes. Do not broaden to appointment, billing, fulfillment, and support simultaneously.

**2. Finish activation of already-written owner capabilities.** The current open handoff says Gmail read/draft code is ready but OAuth setup and deployment are pending; WhatsApp Evolution is disconnected and lead revalidation remains pending; Telegram long-conversation behavior needs an owner retest; Kokoro voice activation is waiting on production configuration; and the personal assistant’s private Slack/agent-template checks remain open (`pendingwork.md`, top section). These items are not all product-code gaps. They are immediate adoption blockers for using AIOS every day. Close them with measured owner acceptance evidence before expanding scope.

**3. Make the owner’s daily/weekly loop explicit.** The homepage provides useful counts and “needs you” queues, but it does not by itself establish the operating rhythm. Define the recurring review of new leads, stale follow-ups, blocked work, approvals, client delivery, spend, and realized outcomes. Every item should resolve to an owner, deadline, and next action; otherwise AIOS becomes another dashboard to check.

**4. Fix KPI meaning before using ROI claims.** There are useful revenue and mission metrics, but mission “hours saved” is currently computed from mission creation-to-completion timestamps (`aios/core/kpi_instrumentation.py`) and is not a measured human-time baseline. The dashboard cost/margin calculation uses a fixed USD/BRL multiplier in one code path. Treat these as directional indicators, not verified savings, gross margin, or causal ROI. Add customer-baseline time and cost evidence before publishing results.

### P1 — Turn the workflow into a sellable managed service

**5. Validate every customer-facing integration in the actual workflow.** Code and tools exist for multiple integrations, but presence in the repo is not proof of an activated customer workflow. The open Gmail, WhatsApp, and voice items are specifically pending. `docs/business-os-scope-limits.md` correctly states that integrations remain unconfigured until credentials, permissions, tests, and approvals are in place. For the first offer, select one channel and one CRM/system of record; verify OAuth/webhook lifecycle, retries, dedupe, opt-out, delivery receipts, and human handoff end to end.

**6. Package onboarding and support around evidence.** The generic `CLIENT_ONBOARDING.md` still describes a VPS-per-client deployment, while the newer `docs/MANAGED_SERVICE.md` selects shared-instance org separation by default and has a dedicated provisioning script. This is a documentation/product-path mismatch. Make one canonical onboarding flow with intake, data map, success baseline, org and user provisioning, BYOK/provider setup, integration permission checks, test cases, go-live approval, rollback/disable procedure, and 7/30-day review. Record who owns incidents and what response window is actually offered.

**7. Make delivery economics observable.** The managed-service model has setup/retainer tiers and monthly reporting, but outcome measurement must cover operator hours, exception rate, approval delay, cost per qualified opportunity, lead conversion, client-visible reliability, and support hours per customer. Current SLO documentation says alerting is a scaffold and identifies missing queue/backup signals (`docs/SLO_SLI.md`). Do not promise percentage uptime until production monitoring and measurement back it up.

**8. Complete a controlled pilot and case study.** The operating-model doc says the dealership pilot is not executed and needs an authorized customer, baseline, success criteria, and founder approval (`docs/AIOS_OPERATING_MODEL.md`). Before charging for a repeatable outcome, capture a baseline and compare it with a fixed pilot period. Define pass/fail in advance, include failure and manual-work rates, and obtain customer permission for any case-study use.

### P1 — Close platform trust gaps before selling software broadly

**9. Verify multi-tenant isolation as a deployed control.** The app has many explicit org-scoped queries and cross-tenant denial tests, and an RLS context/scaffold exists. However, RLS is optional and disabled by default (`aios/db/rls.py`, `docs/SECURITY_RELIABILITY_HARDENING.md`). Repo-level tests do not establish that production Postgres policies are applied and cover every tenant-owned table, worker path, admin route, export, cache, vector store, or file object. For a shared SaaS deployment, this is a launch gate: inventory all tenant data and background paths, enable/test DB-level isolation in staging, run tenant probes against the deployed Postgres, and preserve the evidence. Until then, describe the current model accurately as application-enforced tenant scoping with optional RLS.

**10. Complete customer privacy operations.** Privacy governance, processing registries, rights-request records, and org export/deletion exist in part. The repo’s `docs/DSAR_PRIVACY_GAP_CHECKLIST.md` identifies missing subject-scoped export/deletion, identity verification, legal hold, cross-store retention/purge, vendor handling, and fulfillment audit workflow. These are material for customer data, especially CRM, messages, transcripts, memory, knowledge, and derived data. Build and verify the operational DSAR/retention path and obtain qualified Brazilian legal review before making compliance claims.

**11. Finish the commercial lifecycle only if choosing self-service.** Billing is deliberately disabled by default (`AIOS_BILLING_ENABLED=false`), and the billing Stripe adapter is a sandbox stub in the readiness documentation. Current plans and quotas are real, but a real subscription lifecycle also needs production payment/webhook idempotency, invoices/tax treatment, dunning, cancellations, entitlements, usage dispute handling, and customer support. This is not needed to run a few founder-operated managed pilots; it is required before claiming self-service SaaS billing.

**12. Strengthen production operations evidence.** Backup/restore procedures exist, but the reviewed material does not show a recent restore-drill artifact. SLO/alert docs identify unwired alerting and missing queue/backup metrics. Establish backup success/freshness, queue age, API error rates, provider health, incident ownership, restore RPO/RTO, release rollback, and a monthly access/secret review. The previous readiness snapshot in `docs/BUSINESS_READINESS_STATUS.md` is dated 2026-11-27 and has stale HEAD/worktree evidence; use current production evidence rather than treating that snapshot as present state.

### P2 — Scale from founder service to repeatable product

**13. Build customer-facing mission and approval workflows around nontechnical users.** A mission list/detail UI and stop action exist; the API exposes mission operations and mission-control overview. The owner still needs API-level steps for creating/planning many workflows, while the dashboard mission views are primarily progress/read-only and cancel. OCP has rich department, goal, decision, grant, and task APIs, but the product still needs a guided “what should we improve / what will AIOS do / what needs my approval / what happened” experience for a business owner.

**14. Separate customer admin, operator, and platform support.** The code has org users, memberships, roles, admin views, fleet tools, and internal governance. A sellable hosted service needs a crisp permission matrix, auditable support access, customer-visible audit/history, operator impersonation controls, tenant suspension/export/deletion lifecycle, and a defined break-glass process. Verify these in the deployed product, not only through API unit tests.

**15. Version and install a proven business pack.** Org packs and mission templates are present, but templates are declarative and do not yet constitute a validated industry package that installs agents, grants, workflow rules, real integration mapping, KPI definitions, test fixtures, and rollback as one unit. Package the first proven workflow only after the pilot; version it and maintain a customer-specific configuration layer rather than copying prompts by hand.

## Recommended offer and claims

The current documented managed-service model is the right initial commercial shape for this maturity. Sell a **managed outcome with a narrow scope**, not a general-purpose AIOS license. One sensible starting offer is inbound lead qualification and follow-up for a specific customer segment, provided the actual CRM and messaging path is verified. Price it as setup plus monthly operation, use customer BYOK as documented, and state clearly which provider/channel is used and what human approvals remain.

Customer-facing claims should be limited to:

- AIOS provides supervised agents, workflow visibility, CRM/lead support, and owner approval paths when the selected integrations are configured.
- Usage limits are the real values in `aios/config.py:PLANS` and `aios/core/limits.py:check_org_limits`.
- Business outcomes, uptime, autonomy, compliance, and savings are not guaranteed unless measured and contractually defined.
- The current WhatsApp/Evolution path is documented as unofficial and carries number-ban risk in `docs/MANAGED_SERVICE.md`; do not obscure this in a WhatsApp offer.
- Payments, accounting/tax issuance, payroll, inventory, fulfillment, and legal decisions are not turnkey AIOS capabilities. Finance SOR and fiscal provider components are internal/fail-closed scaffolds, not production finance rails.

Do not market a capability as commercially available just because a route or model exists. The capability registry itself defines saleable maturity as `pilot` or `production` and checks `is_commercially_available` (`aios/governance/capability_registry.py`). Use that discipline for every product claim.

## Suggested execution sequence

### Phase 0 — Owner activation (immediate)

Complete the owner-only pending items already recorded at the top of `pendingwork.md`: validate Gmail setup/deploy, reconnect Evolution and redo lead validation, retest Telegram history, activate voice only if needed, and confirm the private Slack/personal-assistant path. Update the handoff the same turn each item is verified. This provides a real dogfood environment instead of adding more unactivated features.

### Phase 1 — One owner loop (next)

1. Choose one metric and workflow, likely lead response and qualification.
2. Write down baseline volume, response time, conversion, manual effort, and current failure modes.
3. Configure one intake channel, one CRM, one owner notification/approval channel, and an explicit fallback.
4. Ensure the event/source produces a real work item; define dedupe and ownership; capture every attempted action and outcome.
5. Run supervised cases until exceptions and failure recovery are understood; report weekly results with data provenance.

**Exit gate:** a real lead is traceable from intake through qualification, approval, customer-facing action, CRM update, and measured outcome; retries do not duplicate actions; the owner can see and recover every blocked case.

### Phase 2 — One managed pilot

Use an authorized pilot customer, signed scope, data-processing/legal review, baseline and fixed success criteria. Onboard manually with BYOK, one channel and one system of record. Track setup/support hours and exceptions. Hold a customer review before expanding scope.

**Exit gate:** the customer workflow completes repeatedly with receipts; outcomes and cost are measured; restore and incident procedures are demonstrated; privacy boundaries and the customer’s support expectations are documented.

### Phase 3 — Repeatability and software readiness

Only after pilot evidence: harden RLS in deployed Postgres; complete data export/deletion/retention; wire monitoring and restore evidence; align onboarding docs; implement actual subscription lifecycle if self-service remains the goal; install the workflow as a versioned pack; add guided owner UX; onboard a small number of tenants and re-check shared-instance risk.

## Readiness scorecard

| Dimension | Current assessment | Reason |
|---|---|---|
| AI and workflow foundations | **Strong foundation** | Agents, OCP, missions, policies, task worker and APIs are real. |
| Owner visibility | **Useful, incomplete** | Business dashboard and simple mode exist; data does not equal a proven decision cadence or fully guided work loop. |
| End-to-end business outcome | **Not proven** | Goal planning is mostly internal agent work; external business action paths and event templates are incomplete/unactivated. |
| Supervised managed pilot | **Near-term possible after activation and proof** | Provisioning and managed-service model exist, but current integrations and customer pilot evidence are outstanding. |
| Self-service SaaS | **Not ready to claim** | Billing is off; deployed RLS/tenant proof, privacy lifecycle, product onboarding, support and operational evidence are incomplete. |
| Enterprise deployment | **Not ready to claim** | Isolation, audit durability, customer admin/support controls, SLA evidence, legal/privacy review, and customer-side execution/deployment boundaries need proof. |

## Evidence notes and limitations

- Graph navigation surfaced the business run, tenant, billing, onboarding, and security nodes; findings above were then checked against source and documents. The graph result was broad and truncated, so it was used only to locate sources.
- High-value source files reviewed include `aios/core/goal_planner.py`, `aios/core/mission_orchestrator.py`, `aios/core/business_context.py`, `aios/core/event_task_materialization.py`, `aios/core/mission_templates.py`, `aios/api/missions.py`, `aios/dashboard/app.py`, `aios/config.py`, `aios/core/limits.py`, and `aios/db/rls.py`.
- The current worktree was already dirty during the audit (`aios/main.py`, `pyproject.toml`, and graphify outputs/memory). This report does not attribute or alter those changes.
- No tests were run. This was a source/doc analysis, and no product behavior was modified.
