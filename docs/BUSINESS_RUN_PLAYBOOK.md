# Business Run Playbook (human-coordinated)

Status: operator runbook for code in this repo. Not a claim of an unattended
business. A human coordinator starts every run and approves every side effect.

## Hard limits (read first)

- No unattended work. Agents only work inside a run the coordinator created.
- No invented metrics. Only values already stored on the `OrgGoal` are planned.
  Missing target/current shows as `not set`; never fill it with a guess.
- No invented adapters, budgets, deal counts or revenue. The planner never adds
  a business step unless the caller passes `safe_business_action` explicitly.
- Side effects fail closed until the adapter is both configured and approved
  (`AIOS_EXECUTION_APPROVED_ADAPTERS` / org adapter approval). Sandbox receipts
  are not production delivery.
- Slack/Telegram DM wiring, credentials and adapter approvals stay human gates.
  Out-of-scope work goes to `notify_human`; never send/pay/publish externally
  without approval.

## Exact flow

1. Create goal: `POST /api/ocp/goals`
   body: `title`, `description`, `metric_name`, `baseline`, `target`, `current`,
   optional `department_id`, `status: "active"`.
2. Plan (read-only): `plan_from_goal(db, goal_id, actor_id)` in
   `aios/core/goal_planner.py`. Requires an active goal, an existing org and an
   actor from the same org. Up to 3 real active departments are selected by slug
   priority `sales, commercial, operations, cs, finance, executive-secretary`,
   then by slug. Each gets one active agent member if one exists, else `agent=None`.
3. Create run: `POST /api/business-runs` with the returned `BusinessRunSpec`
   (`org_slug`, `title`, `goal_id`, `version`, `steps`). The run is proposed, not
   executing. A founder decision is recorded for the run.
4. Founder approves decision:
   `POST /api/ocp/decisions/{id}/decide` body `{"approve": true}`.
   Requires founder identity (`founder_user_id` or owner role). No founder, no run.
5. Start run: `POST /api/business-runs/{id}/run`. Re-running the same run id is
   idempotent: no duplicate child task, no duplicate adapter receipt.
6. Operator inbox: `GET /api/operator-inbox`, then
   `POST /api/operator-inbox/approvals/{action_id}/approve` or `/reject`.
   Inbox actions reuse the existing `/api/approvals` guards: org match, decision
   authority and self-approval denial. Only pending actions carry action URLs.

Route status: `aios/api/business_runs.py` is included in `aios/api/router.py`.
The paths are live once the app is deployed; unauthenticated calls still return
401.

Inspect the example spec in `examples/business_run.example.json`. It uses
`crm_internal`/`add_activity` only as a sandbox-approved internal adapter call.

## 5-role SOP catalog

These are scope descriptions for human review, not autonomous job titles. Each
role stops and calls `notify_human` when it leaves its scope.

### Coordinator (human)

- Scope: create goals, review plan, propose run, link evidence, decide routing,
  watch inbox, approve/reject pending actions as a non-requester.
- Out-of-scope triggers: any new adapter, new external recipient, budget change,
  legal/sensitive-data question, ambiguous metric.
- Approval: founder decision before run start; separate approval for every
  pending action. Coordinator cannot approve their own request.

### SDR (agent, `sales` / `commercial`)

- Scope: qualify inbound leads from supplied records; write an internal note
  with fit, timing and owner; return evidence for the goal metric.
- Out-of-scope triggers: sending email/WhatsApp externally, discounts, pricing
  promises, importing new lead lists, editing CRM deals.
- Approval: external sends and CRM writes need a PendingAction approved in the
  operator inbox; no approval means blocked, not retried elsewhere.

### Closer (agent, `sales` / `commercial`)

- Scope: prepare an internal summary from an existing qualified deal; propose
  next step to the coordinator.
- Out-of-scope triggers: changing deal value/stage, issuing quotes or contracts,
  collecting/payment data, anything money related.
- Approval: money and contract changes require founder-level decision plus an
  approved adapter; never inferred from goal text.

### CS (agent, `cs` / `operations`)

- Scope: summarize existing tickets/activities; draft an internal retention note.
- Out-of-scope triggers: contacting a customer, promising credits/refunds,
  deleting or bulk-editing records.
- Approval: customer-facing messages and bulk/delete operations fail closed
  until explicitly approved in the inbox.

### Finance (agent, `finance`)

- Scope: read supplied internal records; prepare a reconciliation draft with
  sources named.
- Out-of-scope triggers: paying invoices, issuing refunds, changing bank data,
  exporting sensitive data, inventing totals or revenue.
- Approval: payment rails remain human-only. Sandbox billing is a stub; no real
  HTTP or money movement is implied by a run receipt.

## Operator checklist

1. Confirm the goal has real metric values; fix the goal instead of the plan.
2. Confirm the plan names only existing departments and active agents.
3. Confirm founder decision is approved before calling `/run`.
4. Work pending actions from the inbox; approve only work you did not request.
5. Check receipts and child tasks; on replay expect no new side effect.
6. If an adapter is unapproved or unconfigured, leave the step blocked and
   escalate to the human owner.

## What this does not prove

No authenticated live pilot, real Slack/Telegram DM, real credentials or
production adapter approval is included here. This playbook documents the
control flow only. Revenue/counts in examples are never outcomes.
