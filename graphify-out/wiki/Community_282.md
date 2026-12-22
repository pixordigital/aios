# Community 282

> 30 nodes · cohesion 0.09

## Key Concepts

- **test_webhook_signatures.py** (23 connections) — `tests/test_webhook_signatures.py`
- **_verify_twilio_signature()** (9 connections) — `aios/api/voice_webhook.py`
- **_verify_email_signature()** (8 connections) — `aios/api/email_webhook.py`
- **email_webhook()** (6 connections) — `aios/api/email_webhook.py`
- **_Req** (5 connections) — `tests/test_webhook_signatures.py`
- **test_twilio_accepts_a_genuinely_signed_request()** (5 connections) — `tests/test_webhook_signatures.py`
- **test_twilio_rejects_tampering_and_forgeries()** (4 connections) — `tests/test_webhook_signatures.py`
- **_twilio_sig()** (4 connections) — `tests/test_webhook_signatures.py`
- **test_email_reply_carries_the_sender_forward()** (3 connections) — `tests/test_webhook_signatures.py`
- **test_email_webhook_has_no_generic_hmac_shortcut()** (3 connections) — `tests/test_webhook_signatures.py`
- **test_imap_poller_uses_dispatch_inbound()** (3 connections) — `tests/test_webhook_signatures.py`
- **_mailgun_sig()** (2 connections) — `tests/test_webhook_signatures.py`
- **test_asymmetric_providers_fail_closed_rather_than_faking_it()** (2 connections) — `tests/test_webhook_signatures.py`
- **test_mailgun_signature_scheme()** (2 connections) — `tests/test_webhook_signatures.py`
- **Request** (2 connections)
- **Request** (2 connections)
- **.body()** (1 connections) — `tests/test_webhook_signatures.py`
- **.__init__()** (1 connections) — `tests/test_webhook_signatures.py`
- **post** (1 connections)
- **Verify the provider's real signature scheme. This computed one HMAC-SHA256 hex…** (1 connections) — `aios/api/email_webhook.py`
- **Receive inbound email from provider → dispatch to agent.** (1 connections) — `aios/api/email_webhook.py`
- **Validate Twilio's real signature scheme. Twilio sends `X-Twilio-Signature` =…** (1 connections) — `aios/api/voice_webhook.py`
- **Webhooks and integrations that no provider could ever reach. Each of these…** (1 connections) — `tests/test_webhook_signatures.py`
- **SendGrid is ECDSA over ts+body with the app's public key and SNS is RSA-SHA256;…** (1 connections) — `tests/test_webhook_signatures.py`
- **The old code computed one HMAC-SHA256 hex digest of the body and compared it to…** (1 connections) — `tests/test_webhook_signatures.py`
- *... and 5 more nodes in this community*

## Relationships

- [Community 226](Community_226.md) (6 shared connections)
- [Community 217](Community_217.md) (4 shared connections)
- [Community 216](Community_216.md) (3 shared connections)
- [Community 43](Community_43.md) (2 shared connections)
- [Community 733](Community_733.md) (2 shared connections)
- [Community 87](Community_87.md) (1 shared connections)
- [Community 290](Community_290.md) (1 shared connections)
- [Community 113](Community_113.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `aios/api/email_webhook.py`
- `aios/api/voice_webhook.py`
- `tests/test_webhook_signatures.py`

## Audit Trail

- EXTRACTED: 56 (95%)
- INFERRED: 3 (5%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*