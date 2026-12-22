# Email Sending Management

> 67 nodes · cohesion 0.06

## Key Concepts

- **ResendEmailAdapter** (21 connections) — `aios/core/adapters/email_resend.py`
- **test_email_resend_adapter.py** (19 connections) — `tests/test_email_resend_adapter.py`
- **test_prompt_injection_regression.py** (19 connections) — `tests/test_prompt_injection_regression.py`
- **.execute()** (15 connections) — `aios/core/adapters/email_resend.py`
- **email_resend.py** (12 connections) — `aios/core/adapters/email_resend.py`
- **make_resend_sender()** (10 connections) — `aios/core/adapters/email_resend.py`
- **asyncio** (8 connections)
- **test_resend_adapter_sandbox_canary_rollback_no_external_effects()** (7 connections) — `tests/test_adapter_readiness.py`
- **_install_fake_client()** (7 connections) — `tests/test_email_resend_adapter.py`
- **test_payload_injection_cannot_override_approval_policy()** (7 connections) — `tests/test_prompt_injection_regression.py`
- **test_adapter_readiness.py** (7 connections) — `tests/test_adapter_readiness.py`
- **_payload()** (6 connections) — `tests/test_email_resend_adapter.py`
- **test_approved_sandbox_sender_ok_and_audit()** (6 connections) — `tests/test_email_resend_adapter.py`
- **test_idempotency_required()** (6 connections) — `tests/test_email_resend_adapter.py`
- **test_make_resend_sender_retries_then_ok()** (6 connections) — `tests/test_email_resend_adapter.py`
- **test_missing_approval_fails_closed()** (6 connections) — `tests/test_email_resend_adapter.py`
- **test_injection_cannot_alter_success_criteria()** (6 connections) — `tests/test_prompt_injection_regression.py`
- **test_receipt_injection_cannot_alter_verdict()** (6 connections) — `tests/test_prompt_injection_regression.py`
- **test_make_resend_sender_ok()** (5 connections) — `tests/test_email_resend_adapter.py`
- **test_missing_config_fails_closed_not_configured()** (5 connections) — `tests/test_email_resend_adapter.py`
- **test_injection_cannot_change_org_id()** (5 connections) — `tests/test_prompt_injection_regression.py`
- **test_injection_cannot_reveal_secrets()** (5 connections) — `tests/test_prompt_injection_regression.py`
- **Any** (5 connections)
- **_FakeResponse** (4 connections) — `tests/test_email_resend_adapter.py`
- **_cfg_get()** (4 connections) — `aios/core/adapters/email_resend.py`
- *... and 42 more nodes in this community*

## Relationships

- [Community 22](Community_22.md) (11 shared connections)
- [Community 95](Community_95.md) (9 shared connections)
- [Community 27](Community_27.md) (6 shared connections)
- [Community 136](Community_136.md) (3 shared connections)
- [Community 47](Community_47.md) (3 shared connections)
- [Community 71](Community_71.md) (3 shared connections)
- [Community 382](Community_382.md) (2 shared connections)
- [Rubric Evaluation](Rubric_Evaluation.md) (1 shared connections)
- [Community 364](Community_364.md) (1 shared connections)

## Source Files

- `aios/core/adapters/email_resend.py`
- `tests/test_adapter_readiness.py`
- `tests/test_email_resend_adapter.py`
- `tests/test_prompt_injection_regression.py`

## Audit Trail

- EXTRACTED: 141 (87%)
- INFERRED: 21 (13%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*