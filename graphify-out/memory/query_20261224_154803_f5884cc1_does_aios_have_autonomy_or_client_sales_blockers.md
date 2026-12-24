---
type: "query"
date: "2026-12-24T15:48:03.285631+00:00"
question: "Does AIOS have autonomy or client sales blockers?"
contributor: "graphify"
outcome: "corrected"
correction: "Found two policy gaps: UNKNOWN_SIDE_EFFECT could be allowed at autonomy level 2, and missing decision_level implied founder authority. Both are now fail-closed in autonomy.py."
source_nodes: ["Agent", "AutonomousAgent", "ApprovalManager", "PLANS", "Onboarding"]
---

# Q: Does AIOS have autonomy or client sales blockers?

## Answer

Runtime supports autonomous low-risk actions and capped medium-risk actions; unknown side effects now always require a human, and level 4 cannot assume founder authority when no authority is supplied. The customer onboarding guide now matches the managed-service model. Self-service Stripe is deliberately disabled, not required for current managed pilots. Sources: aios/governance/autonomy.py:87, aios/config.py:367, aios/api/billing.py:1, CLIENT_ONBOARDING.md:1, docs/MANAGED_SERVICE.md:1.

## Outcome

- Signal: corrected
- Correction: Found two policy gaps: UNKNOWN_SIDE_EFFECT could be allowed at autonomy level 2, and missing decision_level implied founder authority. Both are now fail-closed in autonomy.py.

## Source Nodes

- Agent
- AutonomousAgent
- ApprovalManager
- PLANS
- Onboarding