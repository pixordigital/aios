# Autonomy vision design (user directive 2026-12-05)

Vision: aios becomes an agentic system capable of running any real business;
human intervention only when absolutely needed.

Decisions (user Q&A, locked 2026-12-05):
1. Execute: raise autonomy defaults (autonomy level, autonomous business run) + HITL only for risk classes.
2. HITL triggers: existing action_policy risk classes (MONEY, EXTERNAL_COMMITMENT, PII_LEGAL, BULK_COMMS, DESTRUCTIVE, PROD_PUBLISH, ROUTINE_SIDE_EFFECT, UNKNOWN_SIDE_EFFECT).
3. Business scope: all non-stub adapters (crm_internal, whatsapp_evolution, email_resend, calendar_calcom, calendar_google, fulfillment_service). Stub adapters (billing_stripe, accounting_erp, contract_esign, fiscal_provider, payroll_provider, tax_fiscal) stay unapproved.
4. Autonomy default level: 1 (low-risk autonomous; medium+ require approval).

Design decisions (locked):
- D1: missing (None) autonomy level resolves to DEFAULT_AUTONOMY_LEVEL (1); explicit invalid/unknown (bogus, -1, 99) fails closed to 0 (human-only).
- D2: business-run pre-approval gate (DecisionRecord required before first step) is removed; per-step action classification via action_policy decides allow vs HITL.
- D3: business run steps whose actions are risk-class require human decision (existing DecisionRecord/HITL machinery) before execution; non-risk steps run autonomously.

Slice plan (incremental, each slice verified before next):
- Slice 1 (done): autonomy default level 1. Files: aios/governance/autonomy.py, aios/core/tools.py, tests/test_autonomy.py.
- Slice 2 (pending): autonomous business run. Files: aios/core/business_run.py (create_business_run decision creation; advance_business_run decision checks), step action classification, mission transitions, tests: test_business_runs.py, test_business_run_e2e.py, operator_inbox/business approval tests.
- Slice 3 (pending): all non-stub adapters default approval. Files: aios/core/adapters/registry.py, aios/config.py (execution_approved_adapters default), tests: test_business_execution_controlled.py, test_adapters_registry.py.
- Slice 4 (pending): product copy/positioning. Files: website/index.html, docs describing aios as agentic business platform.

Constraints (do not re-litigate): no commit/push/deploy without user authorization; full sharded suite re-run before commit; repo freeze rule.
