# Community 598

> 6 nodes · cohesion 0.33

## Key Concepts

- **_validate_security_config()** (5 connections) — `aios/main.py`
- **TestHTTPSOnly** (3 connections) — `tests/test_security.py`
- **.test_http_app_url_does_not_block_boot()** (3 connections) — `tests/test_security.py`
- **.test_cleartext_public_request_redirects_to_canonical_https()** (1 connections) — `tests/test_security.py`
- **Refuse startup if JWT secret is the default or empty.** (1 connections) — `aios/main.py`
- **No TLS entry point exists yet; boot must not depend on https.** (1 connections) — `tests/test_security.py`

## Relationships

- [Community 9](Community_9.md) (2 shared connections)
- [Community 346](Community_346.md) (1 shared connections)
- [Community 279](Community_279.md) (1 shared connections)

## Source Files

- `aios/main.py`
- `tests/test_security.py`

## Audit Trail

- EXTRACTED: 9 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*