# Community 69

> 22 nodes · cohesion 0.13

## Key Concepts

- **test_template_org_scope.py** (23 connections) — `tests/test_template_org_scope.py`
- **apply_meta_state()** (9 connections) — `aios/api/meta_webhook.py`
- **_tpl()** (6 connections) — `tests/test_template_org_scope.py`
- **test_paused_status_is_recorded()** (4 connections) — `tests/test_template_org_scope.py`
- **test_apply_state_is_idempotent()** (3 connections) — `tests/test_template_org_scope.py`
- **test_none_reason_is_not_treated_as_a_real_reason()** (3 connections) — `tests/test_template_org_scope.py`
- **test_rejection_reason_is_stored_verbatim()** (3 connections) — `tests/test_template_org_scope.py`
- **test_rejection_without_reason_is_stated_not_guessed()** (3 connections) — `tests/test_template_org_scope.py`
- **_mk_tpl()** (2 connections) — `tests/test_template_org_scope.py`
- **test_connection_model_carries_org()** (2 connections) — `tests/test_template_org_scope.py`
- **test_no_agent_submit_tool()** (2 connections) — `tests/test_template_org_scope.py`
- **test_no_plaintext_token_column()** (2 connections) — `tests/test_template_org_scope.py`
- **test_template_lookup_queries_are_org_scoped()** (2 connections) — `tests/test_template_org_scope.py`
- **test_template_model_carries_org_and_waba()** (2 connections) — `tests/test_template_org_scope.py`
- **test_webhook_fails_closed_without_secret()** (2 connections) — `tests/test_template_org_scope.py`
- **test_webhook_secret_is_per_connection()** (1 connections) — `tests/test_template_org_scope.py`
- **Copy Meta's verdict onto our row without embellishing it.** (1 connections) — `aios/api/meta_webhook.py`
- **Tenant-isolation tests for the WhatsApp Template Studio. Templates are per-WABA…** (1 connections) — `tests/test_template_org_scope.py`
- **PAUSED means an approved template stopped being sendable.** (1 connections) — `tests/test_template_org_scope.py`
- **Every template read in the dashboard must carry org_id in the WHERE.** (1 connections) — `tests/test_template_org_scope.py`
- **Submission is human-only by design; an agent submit tool would break that.** (1 connections) — `tests/test_template_org_scope.py`
- **No configured secret means nobody may set our template state.** (1 connections) — `tests/test_template_org_scope.py`

## Relationships

- [Community 9](Community_9.md) (7 shared connections)
- [Community 265](Community_265.md) (3 shared connections)
- [Community 382](Community_382.md) (2 shared connections)
- [Community 733](Community_733.md) (1 shared connections)

## Source Files

- `aios/api/meta_webhook.py`
- `tests/test_template_org_scope.py`

## Audit Trail

- EXTRACTED: 41 (93%)
- INFERRED: 3 (7%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*