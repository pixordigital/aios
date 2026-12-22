# Community 38

> 45 nodes · cohesion 0.07

## Key Concepts

- **test_auth_hardening.py** (24 connections) — `tests/test_auth_hardening.py`
- **test_login_burns_bcrypt_for_unknown_email()** (10 connections) — `tests/test_auth_hardening.py`
- **.run()** (9 connections) — `aios/tools/http_request.py`
- **test_login_still_rejects_unknown_email()** (9 connections) — `tests/test_auth_hardening.py`
- **asyncio** (9 connections)
- **test_totp_verify_invalid_code_records_failure()** (8 connections) — `tests/test_auth_hardening.py`
- **HttpRequestTool** (7 connections) — `aios/tools/http_request.py`
- **test_reset_password_allowlist_denied_records_failure()** (6 connections) — `tests/test_auth_hardening.py`
- **_operator_allows_private()** (5 connections) — `aios/tools/http_request.py`
- **test_agent_cannot_disable_ssrf_guard()** (5 connections) — `tests/test_auth_hardening.py`
- **test_rate_limit_isolates_two_clients_for_same_email()** (5 connections) — `tests/test_auth_hardening.py`
- **test_verify_email_allowlist_denied_records_failure()** (5 connections) — `tests/test_auth_hardening.py`
- **HttpRequestInput** (4 connections) — `aios/tools/http_request.py`
- **_FakeRequest** (4 connections) — `tests/test_auth_hardening.py`
- **test_cloud_metadata_blocked_by_default()** (4 connections) — `tests/test_auth_hardening.py`
- **test_operator_can_still_opt_in_out_of_band()** (4 connections) — `tests/test_auth_hardening.py`
- **_LoginBody** (3 connections) — `tests/test_auth_hardening.py`
- **_noop()** (3 connections) — `tests/test_auth_hardening.py`
- **test_allow_private_not_in_agent_visible_schema()** (3 connections) — `tests/test_auth_hardening.py`
- **fake_record()** (3 connections) — `tests/test_auth_hardening.py`
- **_no_redis()** (2 connections) — `tests/test_auth_hardening.py`
- **test_dummy_hash_is_not_usable_credential()** (2 connections) — `tests/test_auth_hardening.py`
- **test_login_rate_limit_key_includes_client_ip()** (2 connections) — `tests/test_auth_hardening.py`
- **execute()** (1 connections) — `tests/test_auth_hardening.py`
- **scalar_one_or_none()** (1 connections) — `tests/test_auth_hardening.py`
- *... and 20 more nodes in this community*

## Relationships

- [Community 504](Community_504.md) (6 shared connections)
- [Community 226](Community_226.md) (4 shared connections)
- [Community 178](Community_178.md) (3 shared connections)
- [Community 140](Community_140.md) (1 shared connections)
- [Community 225](Community_225.md) (1 shared connections)
- [Community 122](Community_122.md) (1 shared connections)
- [Community 337](Community_337.md) (1 shared connections)
- [Community 344](Community_344.md) (1 shared connections)
- [Community 113](Community_113.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `aios/tools/http_request.py`
- `tests/test_auth_hardening.py`

## Audit Trail

- EXTRACTED: 76 (85%)
- INFERRED: 13 (15%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*