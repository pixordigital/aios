# Community 337

> 33 nodes · cohesion 0.12

## Key Concepts

- **Credential** (31 connections) — `aios/db/models.py`
- **test_credential_scope.py** (20 connections) — `tests/test_credential_scope.py`
- **resolve_scoped_credential()** (19 connections) — `aios/core/credential_scope.py`
- **test_automations_webhook_security.py** (19 connections) — `tests/test_automations_webhook_security.py`
- **CredentialScope** (11 connections) — `aios/db/models.py`
- **_resolve()** (10 connections) — `tests/test_credential_scope.py`
- **_add_scope()** (8 connections) — `tests/test_credential_scope.py`
- **credential_scope.py** (8 connections) — `aios/core/credential_scope.py`
- **test_credential_rotate_reencrypts_and_appends_audit_event()** (6 connections) — `tests/test_automations_webhook_security.py`
- **test_webhook_dispatch_signature_anomaly_records_event_preserves_404()** (6 connections) — `tests/test_automations_webhook_security.py`
- **test_credential_rotation_endpoints_are_org_scoped()** (5 connections) — `tests/test_automations_webhook_security.py`
- **test_scope_mismatch_and_malformed_deny()** (5 connections) — `tests/test_credential_scope.py`
- **test_team_scope_allow()** (5 connections) — `tests/test_credential_scope.py`
- **test_credential_scope_is_unique()** (5 connections) — `tests/test_schema_gaps.py`
- **asyncio** (5 connections)
- **seed()** (4 connections) — `tests/test_credential_scope.py`
- **test_list_automations_returns_workflows()** (4 connections) — `tests/test_automations_webhook_security.py`
- **test_cross_org_deny()** (4 connections) — `tests/test_credential_scope.py`
- **test_agent_scope_allow()** (3 connections) — `tests/test_credential_scope.py`
- **test_missing_context_with_scope_rows_deny()** (3 connections) — `tests/test_credential_scope.py`
- **test_missing_org_denies_even_without_scope_rows()** (3 connections) — `tests/test_credential_scope.py`
- **test_tool_scope_allow()** (3 connections) — `tests/test_credential_scope.py`
- **test_revoked_credential_is_rejected()** (3 connections) — `tests/test_workflow_guardrails.py`
- **test_webhook_anomaly_metric_registered()** (2 connections) — `tests/test_automations_webhook_security.py`
- **test_no_scope_rows_legacy_allow()** (2 connections) — `tests/test_credential_scope.py`
- *... and 8 more nodes in this community*

## Relationships

- [Community 495](Community_495.md) (11 shared connections)
- [Community 9](Community_9.md) (10 shared connections)
- [Community 178](Community_178.md) (10 shared connections)
- [Community 658](Community_658.md) (7 shared connections)
- [Community 733](Community_733.md) (4 shared connections)
- [Community 140](Community_140.md) (4 shared connections)
- [Community 93](Community_93.md) (3 shared connections)
- [Community 158](Community_158.md) (2 shared connections)
- [Community 382](Community_382.md) (2 shared connections)
- [Wizard Smoke Testing](Wizard_Smoke_Testing.md) (2 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 2](Community_2.md) (2 shared connections)

## Source Files

- `aios/core/credential_scope.py`
- `aios/db/models.py`
- `tests/test_automations_webhook_security.py`
- `tests/test_credential_scope.py`
- `tests/test_schema_gaps.py`
- `tests/test_workflow_guardrails.py`

## Audit Trail

- EXTRACTED: 123 (90%)
- INFERRED: 13 (10%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*