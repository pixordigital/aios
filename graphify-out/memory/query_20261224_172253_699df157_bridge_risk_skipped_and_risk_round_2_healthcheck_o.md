---
type: "query"
date: "2026-12-24T17:22:53.216058+00:00"
question: "bridge risk skipped and risk round 2 healthcheck opt direct-attach commit"
contributor: "graphify"
outcome: "useful"
source_nodes: ["cutover_supabase_main_db", "DatabaseBackend"]
---

# Q: bridge risk skipped and risk round 2 healthcheck opt direct-attach commit

## Answer

Docker healthcheck added to watchdog create spec (SSLRequest output-byte probe, proven good/bad on throwaway); prod bridge recreated once via watchdog ~5s gap, now (healthy). Direct supabase-db attach to coolify tested feasible (banner N) but rejected: Coolify recreates supabase-db losing attach, uuid in name, needs env+redeploy. Watchdog installed copy at /opt/aios-supabase-bridge (ExecStart there, sha matches repo). Committed+pushed 6d6ad22 fix(infra) my 8 files only; origin/main==6d6ad22.

## Outcome

- Signal: useful

## Source Nodes

- cutover_supabase_main_db
- DatabaseBackend