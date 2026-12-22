# Community 175

> 23 nodes · cohesion 0.13

## Key Concepts

- **SQLQueryTool** (23 connections) — `aios/tools/sql_query.py`
- **.run()** (11 connections) — `aios/tools/sql_query.py`
- **._check_org_scope()** (6 connections) — `aios/tools/sql_query.py`
- **._mask()** (5 connections) — `aios/tools/sql_query.py`
- **test_every_org_table_requires_an_org_filter()** (5 connections) — `tests/test_security_audit.py`
- **test_server_side_file_and_dos_functions_are_blocked()** (5 connections) — `tests/test_security_audit.py`
- **.test_unknown_caller_org_blocks_everything()** (5 connections) — `tests/test_tool_org_scope.py`
- **parametrize** (5 connections)
- **test_sandbox_blocks_escape_attempts()** (4 connections) — `tests/test_security_audit.py`
- **test_sql_query_blocks_refresh_tokens_table()** (4 connections) — `tests/test_vibesec_scan.py`
- **._org_scoped_tables()** (3 connections) — `aios/tools/sql_query.py`
- **._referenced_tables()** (3 connections) — `aios/tools/sql_query.py`
- **._strip_comments()** (3 connections) — `aios/tools/sql_query.py`
- **test_scoped_query_is_still_allowed()** (3 connections) — `tests/test_security_audit.py`
- **Hide comments AND string bodies, preserving length so offsets line up. Used for…** (1 connections) — `aios/tools/sql_query.py`
- **Hide comments only, keeping string literals intact. org_id literal extraction…** (1 connections) — `aios/tools/sql_query.py`
- **Lower-cased bare table names in FROM/JOIN/INTO/UPDATE position. Quoting and…** (1 connections) — `aios/tools/sql_query.py`
- **Return an error string when `q` could return another org's rows. The previous…** (1 connections) — `aios/tools/sql_query.py`
- **Every table that has an org_id column is tenant data. This replaces a hand-…** (1 connections) — `aios/tools/sql_query.py`
- **30 org_id tables sat in neither the scoped nor the denied list, so…** (1 connections) — `tests/test_security_audit.py`
- **The pg_ check only looked at FROM/JOIN table position, never at call position,…** (1 connections) — `tests/test_security_audit.py`
- **The denylist only matched syntactic call names, so aliasing a banned name to a…** (1 connections) — `tests/test_security_audit.py`
- **No caller org -> no safe scoping is possible, so fail closed.** (1 connections) — `tests/test_tool_org_scope.py`

## Relationships

- [Community 194](Community_194.md) (7 shared connections)
- [Community 224](Community_224.md) (6 shared connections)
- [Community 187](Community_187.md) (5 shared connections)
- [Hybrid Search](Hybrid_Search.md) (2 shared connections)
- [Community 406](Community_406.md) (1 shared connections)
- [Community 226](Community_226.md) (1 shared connections)
- [Community 225](Community_225.md) (1 shared connections)
- [Community 178](Community_178.md) (1 shared connections)
- [Community 42](Community_42.md) (1 shared connections)
- [Community 230](Community_230.md) (1 shared connections)

## Source Files

- `aios/tools/sql_query.py`
- `tests/test_security_audit.py`
- `tests/test_tool_org_scope.py`
- `tests/test_vibesec_scan.py`

## Audit Trail

- EXTRACTED: 51 (85%)
- INFERRED: 9 (15%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*