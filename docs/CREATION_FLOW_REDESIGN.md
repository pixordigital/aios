# Creation Flow Redesign — Proposal

Status: PROPOSED (design-only). Date: 2026-12-03.

## Context

AIOS positioning: human coordinator + role-bound AI employees (HITL).

Video concept mapping (2026-11-29 sweep): blueprints ≈ skills; agent instance ≈
runtime + expertise; wizard auto-fill ≈ progressive disclosure.

Design sweep conclusion: AIOS already implements the concept. Last open design item:
concrete UI redesign proposal for creation flow (wizard → skill-centric).

## Current creation flows

| Flow | Route | Steps | Starts from |
|---|---|---|---|
| Simple | `/dashboard/simple/wizard` → `/dashboard/simple/create` | 1 solution card → 2 business info → 3 intelligence & rules → 4 review/activate | Expertise |
| Advanced | `/dashboard/agents/wizard` → `/dashboard/agents/save` | 1 intent → 2 type → 3 adjustments → 4 review/create | Intent |

Simple flow already skill-centric: `PLUG_AND_PLAY_SOLUTIONS` cards
(whatsapp_atendente / sdr_vendedor / agendador / recuperador).

## Proposal

Creation becomes skill-centric:

1. Expertise — solution/blueprint cards (reuse `PLUG_AND_PLAY_SOLUTIONS` + `agent_templates`).
2. Runtime — name, tone, business info, hours, rules, model tier, autonomy/HITL.
3. Review & activate.

Advanced wizard gains expertise step; intent optional when expertise chosen.

## Options

- A: unify Simple + Advanced into one skill-centric flow.
- B: add "start from solution/blueprint" step to Advanced only.
- C: no change.

## Recommendation

B first (smallest redesign). A later, post-usage-data.

## Constraints

- Proposal slice: design-only. No code/backend/models/migrations.
- No invented numbers/limits. PLANS/config numbers must come from code (`aios/config.py` + `PLANS`).
- HITL policy, autonomy, governance untouched.

## Slice B — design lock (2026-12-03)

Recommended first implementation slice from this proposal. Design lock only.

- Goal: advanced creation can start from expertise.
- Flow: step 1 = expertise cards (`PLUG_AND_PLAY_SOLUTIONS` keys) OR custom intent.
- Expertise → runtime: agent_type + system_prompt via existing `compile_plug_and_play_agent` (Simple compiler reuse). No new backend.
- Runtime step: name, tone, business info, hours, rules, model tier (Simple steps 2/3 fields).
- Review/activate: existing step 4 governance (HITL/autonomy untouched).
- Constraints: no new backend/models/migrations; no invented numbers; golden rules kept.

## Open questions (owner decision)

- Which verticals/solutions to add beyond 4.
- Autonomy level per solution.
- L3–L4 positioning/pricing.
