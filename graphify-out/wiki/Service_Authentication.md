# Service Authentication

> 74 nodes · cohesion 0.06

## Key Concepts

- **test_arvo_integration.py** (47 connections) — `tests/test_arvo_integration.py`
- **sign_request()** (38 connections) — `aios/integrations/arvo/auth.py`
- **_clear_nonces()** (26 connections) — `aios/integrations/arvo/auth.py`
- **verify_request()** (21 connections) — `aios/integrations/arvo/auth.py`
- **arvo/auth.py** (19 connections) — `aios/integrations/arvo/auth.py`
- **_clear_events()** (18 connections) — `aios/integrations/arvo/routes.py`
- **test_commitment_audit_failure_after_enqueue_keeps_reservation()** (15 connections) — `tests/test_arvo_integration.py`
- **test_action_verified_db_failure_does_not_cache_event()** (14 connections) — `tests/test_arvo_integration.py`
- **test_completion_failure_marker_survives_past_60s()** (13 connections) — `tests/test_arvo_integration.py`
- **test_commitment_no_org_completion_failure_caches_full_response()** (10 connections) — `tests/test_arvo_integration.py`
- **test_arvo_allowlist_events()** (9 connections) — `tests/test_arvo_integration.py`
- **test_commitment_enqueue_failure_leaves_no_audit()** (9 connections) — `tests/test_arvo_integration.py`
- **test_arvo_allowlist_deals()** (8 connections) — `tests/test_arvo_integration.py`
- **verification_keys()** (7 connections) — `aios/integrations/arvo/auth.py`
- **test_action_executed_event_audits()** (7 connections) — `tests/test_arvo_integration.py`
- **test_deals_endpoint_auth_and_org_scoping()** (7 connections) — `tests/test_arvo_integration.py`
- **_normalize_query()** (6 connections) — `aios/integrations/arvo/auth.py`
- **test_action_verified_updates_deal()** (6 connections) — `tests/test_arvo_integration.py`
- **test_signature_covers_query_and_idempotency_key()** (6 connections) — `tests/test_arvo_integration.py`
- **test_hmac_key_map_spaced_entry_verifies_and_tamper_rejected()** (5 connections) — `tests/test_arvo_integration.py`
- **test_hmac_key_rotation_map_accepts_secondary_and_primary()** (5 connections) — `tests/test_arvo_integration.py`
- **test_hmac_rejects_query_and_idempotency_key_tampering()** (5 connections) — `tests/test_arvo_integration.py`
- **test_suite_health_both()** (5 connections) — `tests/test_suite_integration.py`
- **_body_hash()** (4 connections) — `aios/integrations/arvo/auth.py`
- **_register_nonce()** (4 connections) — `aios/integrations/arvo/auth.py`
- *... and 49 more nodes in this community*

## Relationships

- [Community 515](Community_515.md) (17 shared connections)
- [Community 1](Community_1.md) (10 shared connections)
- [Wizard Smoke Testing](Wizard_Smoke_Testing.md) (9 shared connections)
- [Community 62](Community_62.md) (8 shared connections)
- [Community 9](Community_9.md) (7 shared connections)
- [Community 217](Community_217.md) (5 shared connections)
- [Community 290](Community_290.md) (4 shared connections)
- [Community 97](Community_97.md) (3 shared connections)
- [Community 245](Community_245.md) (3 shared connections)
- [Community 2](Community_2.md) (3 shared connections)
- [Community 599](Community_599.md) (2 shared connections)
- [Community 20](Community_20.md) (1 shared connections)

## Source Files

- `aios/integrations/arvo/auth.py`
- `aios/integrations/arvo/routes.py`
- `tests/test_arvo_integration.py`
- `tests/test_suite_integration.py`

## Audit Trail

- EXTRACTED: 211 (89%)
- INFERRED: 25 (11%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*