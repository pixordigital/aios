# Community 438

> 73 nodes · cohesion 0.05

## Key Concepts

- **ToolEngine** (110 connections) — `aios/core/tools.py`
- **.execute()** (40 connections) — `aios/core/tools.py`
- **ToolExecutionError** (18 connections) — `aios/core/tools.py`
- **test_action_policy_guardrails.py** (15 connections) — `tests/test_action_policy_guardrails.py`
- **test_tool_engine_allows_valid_approval_proof_only_for_bound_call()** (9 connections) — `tests/test_tools.py`
- **test_tool_engine_fail_closed_unknown_tool()** (8 connections) — `tests/test_action_policy.py`
- **TestNonIdempotentToolsAreNotRetried** (7 connections) — `tests/test_audit_blockers.py`
- **test_tool_engine_blocks_risky_without_approval()** (7 connections) — `tests/test_action_policy.py`
- **TestNoPhantomToolNames** (6 connections) — `tests/test_team_managers.py`
- **_RecordingSendEmail** (6 connections) — `tests/test_tools.py`
- **._load()** (6 connections) — `aios/core/tools.py`
- **is_denied()** (6 connections) — `aios/core/action_policy.py`
- **.schemas()** (6 connections) — `aios/core/tools.py`
- **test_tool_engine_autonomy_level_zero_blocks_without_proof()** (6 connections) — `tests/test_tools.py`
- **test_tool_engine_rejects_missing_or_forged_approval_proof()** (6 connections) — `tests/test_tools.py`
- **TestSolutions** (5 connections) — `tests/test_lojista_signals.py`
- **TestRegistryConsistency** (5 connections) — `tests/test_tool_org_scope.py`
- **get_metrics()** (5 connections) — `aios/api/analytics.py`
- **test_tool_engine_allows_read_only_without_approval()** (5 connections) — `tests/test_action_policy.py`
- **.test_send_email_runs_once()** (5 connections) — `tests/test_audit_blockers.py`
- **.test_send_whatsapp_runs_once()** (5 connections) — `tests/test_audit_blockers.py`
- **test_tool_engine_injects_actor_identity_to_rag_tool()** (5 connections) — `tests/test_knowledge_access.py`
- **test_http_get_rejects_plain_http_instead_of_raising_nameerror()** (5 connections) — `tests/test_tool_execution_and_guards.py`
- **test_inactive_db_tool_is_rejected()** (5 connections) — `tests/test_workflow_guardrails.py`
- **._ensure_actor_context()** (4 connections) — `aios/core/tools.py`
- *... and 48 more nodes in this community*

## Relationships

- [Community 47](Community_47.md) (19 shared connections)
- [Community 609](Community_609.md) (18 shared connections)
- [Hybrid Search](Hybrid_Search.md) (13 shared connections)
- [Community 228](Community_228.md) (10 shared connections)
- [Community 4](Community_4.md) (7 shared connections)
- [Community 34](Community_34.md) (7 shared connections)
- [Community 86](Community_86.md) (6 shared connections)
- [Community 52](Community_52.md) (5 shared connections)
- [Community 14](Community_14.md) (4 shared connections)
- [Community 518](Community_518.md) (4 shared connections)
- [Community 217](Community_217.md) (4 shared connections)
- [Approval Management](Approval_Management.md) (3 shared connections)

## Source Files

- `aios/api/analytics.py`
- `aios/core/action_policy.py`
- `aios/core/tools.py`
- `tests/test_action_policy.py`
- `tests/test_action_policy_guardrails.py`
- `tests/test_audit_blockers.py`
- `tests/test_knowledge_access.py`
- `tests/test_lojista_signals.py`
- `tests/test_mcp_external.py`
- `tests/test_personal_assistant_template.py`
- `tests/test_team_managers.py`
- `tests/test_tool_execution_and_guards.py`
- `tests/test_tool_org_scope.py`
- `tests/test_tool_registry_closure.py`
- `tests/test_tools.py`
- `tests/test_workflow_guardrails.py`

## Audit Trail

- EXTRACTED: 205 (73%)
- INFERRED: 75 (27%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*