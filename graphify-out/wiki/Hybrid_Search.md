# Hybrid Search

> 46 nodes · cohesion 0.08

## Key Concepts

- **test_tool_execution_and_guards.py** (43 connections) — `tests/test_tool_execution_and_guards.py`
- **asyncio** (15 connections)
- **.run()** (12 connections) — `aios/tools/send_whatsapp.py`
- **SendWhatsAppTool** (11 connections) — `aios/tools/send_whatsapp.py`
- **test_customer_authored_dynamic_tool_runs()** (8 connections) — `tests/test_tool_execution_and_guards.py`
- **_record_send()** (7 connections) — `tests/test_tool_execution_and_guards.py`
- **test_send_whatsapp_accepts_active_owned_instances()** (7 connections) — `tests/test_tool_execution_and_guards.py`
- **test_send_whatsapp_rejects_unowned_instance_even_when_explicit()** (7 connections) — `tests/test_tool_execution_and_guards.py`
- **_sql()** (6 connections) — `tests/test_tool_execution_and_guards.py`
- **test_hybrid_search_finds_stored_vectors()** (6 connections) — `tests/test_tool_execution_and_guards.py`
- **test_send_whatsapp_fails_closed_if_ownership_check_errors()** (6 connections) — `tests/test_tool_execution_and_guards.py`
- **test_send_whatsapp_rejects_inactive_owned_instance()** (6 connections) — `tests/test_tool_execution_and_guards.py`
- **test_send_whatsapp_without_org_context_fails_closed()** (6 connections) — `tests/test_tool_execution_and_guards.py`
- **ProactiveAlertsTool** (5 connections) — `aios/tools/proactive_alerts.py`
- **ReadFileTool** (5 connections) — `aios/tools/read_file.py`
- **.run()** (5 connections) — `aios/tools/proactive_alerts.py`
- **test_code_tool_executes()** (5 connections) — `tests/test_tool_execution_and_guards.py`
- **test_current_datetime_returns_the_time()** (5 connections) — `tests/test_tool_execution_and_guards.py`
- **test_proactive_alerts_takes_no_org_argument()** (5 connections) — `tests/test_tool_execution_and_guards.py`
- **test_tool_advertises_its_arguments()** (5 connections) — `tests/test_tool_execution_and_guards.py`
- **test_quoted_and_schema_qualified_org_tables_still_require_scoping()** (4 connections) — `tests/test_tool_execution_and_guards.py`
- **test_quoted_and_schema_qualified_secret_tables_are_denied()** (4 connections) — `tests/test_tool_execution_and_guards.py`
- **test_read_file_does_not_wait_for_a_session_nobody_injects()** (4 connections) — `tests/test_tool_execution_and_guards.py`
- **test_argument_shape_errors_are_not_retried()** (3 connections) — `tests/test_tool_execution_and_guards.py`
- **test_scoped_query_is_still_allowed()** (3 connections) — `tests/test_tool_execution_and_guards.py`
- *... and 21 more nodes in this community*

## Relationships

- [Community 438](Community_438.md) (13 shared connections)
- [Community 330](Community_330.md) (6 shared connections)
- [Community 609](Community_609.md) (5 shared connections)
- [Community 111](Community_111.md) (5 shared connections)
- [Community 230](Community_230.md) (5 shared connections)
- [Community 225](Community_225.md) (3 shared connections)
- [Community 128](Community_128.md) (3 shared connections)
- [Community 178](Community_178.md) (2 shared connections)
- [Community 156](Community_156.md) (2 shared connections)
- [Community 175](Community_175.md) (2 shared connections)
- [Community 354](Community_354.md) (2 shared connections)
- [Community 68](Community_68.md) (2 shared connections)

## Source Files

- `aios/tools/proactive_alerts.py`
- `aios/tools/read_file.py`
- `aios/tools/send_whatsapp.py`
- `tests/test_tool_execution_and_guards.py`

## Audit Trail

- EXTRACTED: 121 (86%)
- INFERRED: 19 (14%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*