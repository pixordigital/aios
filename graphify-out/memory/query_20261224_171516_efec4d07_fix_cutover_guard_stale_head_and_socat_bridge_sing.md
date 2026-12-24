---
type: "query"
date: "2026-12-24T17:15:16.932169+00:00"
question: "fix cutover guard stale head and socat bridge single-path risk"
contributor: "graphify"
outcome: "useful"
source_nodes: ["cutover_supabase_main_db", "evaluate_versions", "code_head"]
---

# Q: fix cutover guard stale head and socat bridge single-path risk

## Answer

Cutover: DEFAULT_HEAD hardcoded e1f2 removed, guard now defaults to code_head() mb6a7b8c9d0e1, pin fails closed; 5 new tests, live PASS. Bridge: codified deploy/supabase_bridge_watchdog.sh + systemd timer every 1min User=pixor; recreate only if missing, healthy=no-op, prod id 7ca3c6eb restarts=0 untouched, health ready ok. Repair paths tested on throwaway bridge :18778.

## Outcome

- Signal: useful

## Source Nodes

- cutover_supabase_main_db
- evaluate_versions
- code_head