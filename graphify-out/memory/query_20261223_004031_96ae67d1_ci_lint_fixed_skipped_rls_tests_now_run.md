---
type: "query"
date: "2026-12-23T00:40:31.205690+00:00"
question: "ci lint fixed skipped rls tests now run"
contributor: "graphify"
outcome: "useful"
source_nodes: ["ci_fix", "ruff", "lint", "test_rls_scaffold_live", "test_rls_scaffold_row_level"]
---

# Q: ci lint fixed skipped rls tests now run

## Answer

CI lint fixed: ruff check aios/ now clean (fixed F821 RedirectResponse import + status_code kwarg in aios/api/auth.py, F841 in aios/core/cost_estimator.py with defaults now used, F821 logger in aios/core/schedule_service.py, F401 urlparse in aios/main.py, E741 l in aios/tools/gmail.py). Skipped RLS tests now run in CI: tests/test_rls_scaffold_live.py falls back to AIOS_TEST_PG_DSN, prepares table users, applies RLS scaffold migration via Alembic Operations; tests/test_rls_scaffold_row_level.py runs scripts/test_rls_scaffold_row_level.sh (docker + psql; ci.yml test job installs postgresql-client). ci.yml: added apt-get install postgresql-client step in test job.

## Outcome

- Signal: useful

## Source Nodes

- ci_fix
- ruff
- lint
- test_rls_scaffold_live
- test_rls_scaffold_row_level