# Community 407

> 14 nodes · cohesion 0.16

## Key Concepts

- **TestDashboardCSRF** (4 connections) — `tests/test_security.py`
- **.test_cross_origin_rejected()** (4 connections) — `tests/test_security.py`
- **AsyncClient** (4 connections)
- **TestUnauthenticatedEndpoints** (3 connections) — `tests/test_security.py`
- **TestWebhookFailClosed** (3 connections) — `tests/test_security.py`
- **.test_public_origin_via_proxy_allowed()** (3 connections) — `tests/test_security.py`
- **.test_requires_auth()** (3 connections) — `tests/test_security.py`
- **.test_evolution_missing_signature()** (2 connections) — `tests/test_security.py`
- **parametrize** (2 connections)
- **Dashboard state-changing routes must reject cross-origin requests.** (1 connections) — `tests/test_security.py`
- **Authenticated request with a foreign Referer must be rejected (403).** (1 connections) — `tests/test_security.py`
- **Same-origin POST behind proxy: Referer = X-Forwarded origin passes CSRF.** (1 connections) — `tests/test_security.py`
- **Previously-unauthenticated endpoints must now require auth.** (1 connections) — `tests/test_security.py`
- **Webhooks must reject requests with missing signatures.** (1 connections) — `tests/test_security.py`

## Relationships

- [Community 9](Community_9.md) (3 shared connections)

## Source Files

- `tests/test_security.py`

## Audit Trail

- EXTRACTED: 18 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*