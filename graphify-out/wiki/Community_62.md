# Community 62

> 40 nodes · cohesion 0.08

## Key Concepts

- **test_suite_integration.py** (38 connections) — `tests/test_suite_integration.py`
- **publisher.py** (24 connections) — `aios/integrations/arvo/publisher.py`
- **IntegrationOutbox** (18 connections) — `aios/db/models.py`
- **enqueue_outbox()** (15 connections) — `aios/integrations/arvo/publisher.py`
- **integration_outbox_flush()** (9 connections) — `aios/integrations/arvo/publisher.py`
- **flush_outbox()** (8 connections) — `aios/integrations/arvo/publisher.py`
- **test_session_bound_enqueue_failure_keeps_domain_transaction()** (8 connections) — `tests/test_suite_integration.py`
- **_notify_exhausted()** (7 connections) — `aios/integrations/arvo/publisher.py`
- **test_outbox_single_flush_records_failed_attempts()** (7 connections) — `tests/test_suite_integration.py`
- **test_suite_hmac_cross()** (7 connections) — `tests/test_suite_integration.py`
- **_deliver()** (6 connections) — `aios/integrations/arvo/publisher.py`
- **schedule_flush()** (5 connections) — `aios/integrations/arvo/publisher.py`
- **test_commitment_processing_is_org_scoped()** (5 connections) — `tests/test_suite_integration.py`
- **_claim_rows()** (4 connections) — `aios/integrations/arvo/publisher.py`
- **test_dashboard_sso_arvo_disabled_fails_closed()** (4 connections) — `tests/test_suite_integration.py`
- **test_suite_imports()** (3 connections) — `tests/test_suite_integration.py`
- **_flush_after_commit()** (2 connections) — `aios/integrations/arvo/publisher.py`
- **_arvo_auth_path()** (2 connections) — `tests/test_suite_integration.py`
- **no_enqueue()** (2 connections) — `tests/test_suite_integration.py`
- **fail_send()** (2 connections) — `tests/test_suite_integration.py`
- **test_suite_control_center_exists()** (2 connections) — `tests/test_suite_integration.py`
- **needs_arvo** (2 connections)
- **__init__()** (1 connections) — `tests/test_suite_integration.py`
- **no_enqueue()** (1 connections) — `tests/test_suite_integration.py`
- **fail_outbox()** (1 connections) — `tests/test_suite_integration.py`
- *... and 15 more nodes in this community*

## Relationships

- [Community 9](Community_9.md) (8 shared connections)
- [Service Authentication](Service_Authentication.md) (8 shared connections)
- [Community 97](Community_97.md) (7 shared connections)
- [Community 40](Community_40.md) (6 shared connections)
- [Community 599](Community_599.md) (5 shared connections)
- [Transaction Management](Transaction_Management.md) (5 shared connections)
- [Wizard Smoke Testing](Wizard_Smoke_Testing.md) (3 shared connections)
- [Community 25](Community_25.md) (3 shared connections)
- [Community 412](Community_412.md) (2 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 515](Community_515.md) (2 shared connections)
- [Community 495](Community_495.md) (2 shared connections)

## Source Files

- `aios/db/models.py`
- `aios/integrations/arvo/publisher.py`
- `tests/test_suite_integration.py`

## Audit Trail

- EXTRACTED: 117 (87%)
- INFERRED: 18 (13%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*