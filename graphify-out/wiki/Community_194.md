# Community 194

> 18 nodes · cohesion 0.21

## Key Concepts

- **asyncio** (13 connections)
- **TestSqlOrgScopeBypass** (9 connections) — `tests/test_tool_org_scope.py`
- **TestSqlOrgScoping** (9 connections) — `tests/test_tool_org_scope.py`
- **._tool()** (6 connections) — `tests/test_tool_org_scope.py`
- **._tool()** (5 connections) — `tests/test_tool_org_scope.py`
- **.test_engine_passes_org_end_to_end()** (5 connections) — `tests/test_tool_org_scope.py`
- **.test_bypass_attempt_is_blocked()** (4 connections) — `tests/test_tool_org_scope.py`
- **.test_commented_duplicate_org_id_is_not_a_bypass()** (4 connections) — `tests/test_tool_org_scope.py`
- **.test_legitimate_scoped_query_still_works()** (4 connections) — `tests/test_tool_org_scope.py`
- **.test_mask_preserves_structure_and_length()** (3 connections) — `tests/test_tool_org_scope.py`
- **.test_mixed_org_refused()** (3 connections) — `tests/test_tool_org_scope.py`
- **.test_other_org_refused()** (3 connections) — `tests/test_tool_org_scope.py`
- **.test_scoped_table_requires_own_org()** (3 connections) — `tests/test_tool_org_scope.py`
- **.test_sensitive_tables_denied_even_with_org()** (3 connections) — `tests/test_tool_org_scope.py`
- **parametrize** (2 connections)
- **CRITICAL regression: the org guard used to be satisfied by an org_id='<mine>'…** (1 connections) — `tests/test_tool_org_scope.py`
- **A commented-out second org_id is ignored by SQL, so the query really is scoped…** (1 connections) — `tests/test_tool_org_scope.py`
- **Through ToolEngine.execute, not by setting _org_id by hand.** (1 connections) — `tests/test_tool_org_scope.py`

## Relationships

- [Community 175](Community_175.md) (7 shared connections)
- [Community 406](Community_406.md) (5 shared connections)
- [Community 438](Community_438.md) (3 shared connections)

## Source Files

- `tests/test_tool_org_scope.py`

## Audit Trail

- EXTRACTED: 43 (91%)
- INFERRED: 4 (9%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*