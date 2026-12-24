---
type: "query"
date: "2026-12-23T23:16:00.086380+00:00"
question: "Where are AIOS dashboard navigation and home UX implemented?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["dashboard_home()", "Settings", "app.py"]
---

# Q: Where are AIOS dashboard navigation and home UX implemented?

## Answer

The shared dashboard shell is aios/dashboard/templates/base.html; home route dashboard_home() in aios/dashboard/app.py renders dashboard.html. Home aggregates usage rings, approvals, pipeline/revenue KPIs, agent verification state, and workflow status. Representative navigation and settings references should be cross-checked in base.html and settings.html.

## Outcome

- Signal: useful

## Source Nodes

- dashboard_home()
- Settings
- app.py