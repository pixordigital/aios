---
type: "query"
date: "2026-12-22T23:39:51.945168+00:00"
question: "rls row-level filtering verified"
contributor: "graphify"
outcome: "useful"
source_nodes: ["rls_scaffold_row_level", "test_rls_scaffold_row_level", "tests/test_rls_scaffold_migration.py", "tests/test_rls_scaffold_live.py"]
---

# Q: rls row-level filtering verified

## Answer

RLS row-level filtering verified on disposable Postgres: no org set -> 0 rows, org-a -> 1 row, bogus org -> 0 rows. Added tests/test_rls_scaffold_row_level.py (runs scripts/test_rls_scaffold_row_level.sh, skips without docker) plus tests/test_rls_scaffold_migration.py (SQL emission, no-op gating) and tests/test_rls_scaffold_live.py (live policy check, skips without DSN). All pass.

## Outcome

- Signal: useful

## Source Nodes

- rls_scaffold_row_level
- test_rls_scaffold_row_level
- tests/test_rls_scaffold_migration.py
- tests/test_rls_scaffold_live.py