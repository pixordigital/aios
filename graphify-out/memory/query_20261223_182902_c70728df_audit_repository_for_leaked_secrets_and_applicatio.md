---
type: "query"
date: "2026-12-23T18:29:02.898654+00:00"
question: "Audit repository for leaked secrets and application security exposure"
contributor: "graphify"
outcome: "useful"
source_nodes: ["Auth", "routes", "get_current_user", "get_dashboard_user"]
---

# Q: Audit repository for leaked secrets and application security exposure

## Answer

No tracked .env or deleted secret files found; .env is gitignored. Credential scan found no obvious hardcoded provider/API tokens. Concrete issue: unauthenticated /system/scheduler exposes live agent IDs/names and runtime/error telemetry; /system/context exposes aggregate cache counts only. Login allowlist is empty by default and startup only warns, so any already-provisioned user can authenticate unless deployment sets AIOS_LOGIN_ALLOWLIST. No Flagship integration references found.

## Outcome

- Signal: useful

## Source Nodes

- Auth
- routes
- get_current_user
- get_dashboard_user