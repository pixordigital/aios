# Community 512

> 59 nodes · cohesion 0.06

## Key Concepts

- **evolution_webhook.py** (32 connections) — `aios/api/evolution_webhook.py`
- **evolution_webhook()** (20 connections) — `aios/api/evolution_webhook.py`
- **_verify_request()** (16 connections) — `aios/api/evolution_webhook.py`
- **_channel_api_key()** (12 connections) — `aios/api/evolution_webhook.py`
- **test_whatsapp_webhook.py** (12 connections) — `tests/test_whatsapp_webhook.py`
- **_parse_message()** (11 connections) — `aios/api/evolution_webhook.py`
- **_verify_evolution_sig()** (11 connections) — `aios/api/evolution_webhook.py`
- **_Req** (10 connections) — `tests/test_evolution_channel.py`
- **TestEvolutionWebhookAuth** (8 connections) — `tests/test_evolution_channel.py`
- **TestParseMessage** (8 connections) — `tests/test_whatsapp_webhook.py`
- **TestSignatureVerification** (8 connections) — `tests/test_whatsapp_webhook.py`
- **TestWebhookAuthUsesTheDecryptedKey** (6 connections) — `tests/test_audit_blockers.py`
- **.test_stored_ciphertext_is_not_used_as_the_webhook_secret()** (5 connections) — `tests/test_whatsapp_webhook.py`
- **_resolve_channel()** (4 connections) — `aios/api/evolution_webhook.py`
- **is_opt_out()** (4 connections) — `aios/core/whatsapp_guard.py`
- **record_opt_out()** (4 connections) — `aios/core/whatsapp_guard.py`
- **.test_ciphertext_is_not_the_secret()** (4 connections) — `tests/test_audit_blockers.py`
- **.test_hmac_body_path_still_works()** (4 connections) — `tests/test_evolution_channel.py`
- **verify_evolution_webhook()** (3 connections) — `aios/api/evolution_webhook.py`
- **human_handover_needed()** (3 connections) — `aios/core/whatsapp_guard.py`
- **is_opt_in()** (3 connections) — `aios/core/whatsapp_guard.py`
- **record_opt_in()** (3 connections) — `aios/core/whatsapp_guard.py`
- **.test_missing_key_is_empty()** (3 connections) — `tests/test_audit_blockers.py`
- **.test_plaintext_key_still_works()** (3 connections) — `tests/test_audit_blockers.py`
- **.test_all_supported_headers()** (3 connections) — `tests/test_evolution_channel.py`
- *... and 34 more nodes in this community*

## Relationships

- [Community 230](Community_230.md) (11 shared connections)
- [Community 156](Community_156.md) (11 shared connections)
- [Community 217](Community_217.md) (8 shared connections)
- [Community 733](Community_733.md) (6 shared connections)
- [Community 110](Community_110.md) (5 shared connections)
- [Community 33](Community_33.md) (3 shared connections)
- [Community 667](Community_667.md) (2 shared connections)
- [Community 216](Community_216.md) (2 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 290](Community_290.md) (2 shared connections)
- [Community 382](Community_382.md) (2 shared connections)
- [Community 229](Community_229.md) (2 shared connections)

## Source Files

- `aios/api/evolution_webhook.py`
- `aios/core/whatsapp_guard.py`
- `tests/test_audit_blockers.py`
- `tests/test_evolution_channel.py`
- `tests/test_whatsapp_webhook.py`

## Audit Trail

- EXTRACTED: 154 (96%)
- INFERRED: 6 (4%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*