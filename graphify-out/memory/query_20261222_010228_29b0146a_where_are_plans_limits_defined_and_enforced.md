---
type: "query"
date: "2026-12-22T01:02:28.638942+00:00"
question: "Where are PLANS limits defined and enforced?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["check_org_limits()", "get_plans()", "limits.py"]
---

# Q: Where are PLANS limits defined and enforced?

## Answer

Expanded from original query via vocab: [billing, limits, plans]. PLANS defined in aios/config.py, enforced by check_org_limits() aios/core/limits.py:L232; get_plans() aios/api/billing.py:L57 serves billing. Query-first with --budget 1000 returned both in 32 nodes.

## Outcome

- Signal: useful

## Source Nodes

- check_org_limits()
- get_plans()
- limits.py