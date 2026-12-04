# B5.4 Spec: CRM sync and interaction recording at each step with outcome evidence

Source: `docs/TRANSFORMATION/IMPLEMENTATION_ROADMAP.md:136` ("5.4 | CRM sync and interaction recording at each step with outcome evidence").

Status: SPEC (decided design; implementation open).

## Current state (verified facts)

- CRM models live in `aios/core/crm_intelligence.py` (Deal, Account, Contact, InteractionEvent); `crm_handoff.record_interaction` still writes legacy mirrors (`sdr_history`, `last_contacted_at`, `last_summary`, `last_touch` compat) — `docs/CRM_SCHEMA_GAPS.md` says InteractionEvent is the canonical timeline, typed deal links (`crm_deals.account_id/contact_id`) are canonical.
- Mission tasks already carry `outcome_evidence` (JSON list) and business steps that are blocked on the adapter boundary get `outcome_evidence` with `blocked_reason` / `adapter` / `action` (mission_orchestrator dispatch path).
- No code path currently links a CRM interaction (deal/contact/account/InteractionEvent rows) to a mission task or mission outcome.

## Proposed wiring (minimal)

1. When a business step executes via the controlled adapter boundary (kind="business"), after the side effect is claimed (idempotent receipt), record the CRM interaction:
   - upsert/lookup the linked Deal (via existing `crm_intelligence` deal helpers, same-org, fail-closed on cross-org link attempts),
   - record an `InteractionEvent` for the interaction,
   - set the mission task's `outcome_evidence` entry: `{"kind": "crm_interaction", "task_key": ..., "deal_id": ..., "interaction_event_id": ..., "adapter": ..., "action": ...}`.
2. On task terminal (completed/failed), the existing `outcome_evidence` merge keeps the CRM entry (it is appended, not replaced).
3. Fail-closed: cross-org CRM link attempts must be rejected (no fallback), consistent with existing CRM link rules.

## Open within this spec
- Which existing CRM helper(s) to reuse for deal upsert/interaction recording (needs code inspection of `crm_handoff` / `crm_intelligence` APIs).
- Whether CRM writes for business steps go through the same controlled adapter boundary as other side effects (human gate rules apply).

## Not done in this slice (per pendingwork notes)
- B5.4 was recorded open "by design/scope"; this spec is the design input for whoever picks it up.
