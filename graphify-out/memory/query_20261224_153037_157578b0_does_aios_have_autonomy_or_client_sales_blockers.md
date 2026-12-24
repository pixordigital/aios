---
type: "query"
date: "2026-12-24T15:30:37.258212+00:00"
question: "Does AIOS have autonomy or client sales blockers?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["Agent", "AutonomousAgent", "ApprovalManager", "PLANS", "Onboarding"]
---

# Q: Does AIOS have autonomy or client sales blockers?

## Answer

Runtime supports deterministic autonomy levels and risk-based HITL. Agent creation gates explicit autonomous grants on a permission contract and a supervised run. PLANS currently include free/starter/pro/enterprise/unlimited, with DEFAULT_PLAN free; this alone does not establish a sales blocker. Source locations: aios/governance/autonomy.py:1, aios/api/agents.py:22, aios/config.py:367.

## Outcome

- Signal: useful

## Source Nodes

- Agent
- AutonomousAgent
- ApprovalManager
- PLANS
- Onboarding