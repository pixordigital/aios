# Community 280

> 21 nodes · cohesion 0.13

## Key Concepts

- **Request** (11 connections)
- **rls_middleware()** (9 connections) — `aios/main.py`
- **middleware** (9 connections)
- **_impersonation_allowed()** (7 connections) — `aios/main.py`
- **dashboard_csrf()** (6 connections) — `aios/main.py`
- **dashboard_auth()** (5 connections) — `aios/main.py`
- **disabled_billing_404()** (4 connections) — `aios/main.py`
- **enforce_https()** (4 connections) — `aios/main.py`
- **limit_body_size()** (4 connections) — `aios/main.py`
- **rate_limit_handler()** (4 connections) — `aios/main.py`
- **request_logging()** (4 connections) — `aios/main.py`
- **trace_middleware()** (4 connections) — `aios/main.py`
- **security_headers()** (3 connections) — `aios/main.py`
- **2) Postgres RLS scaffold** (3 connections) — `docs/SECURITY_RELIABILITY_HARDENING.md`
- **exception_handler** (1 connections)
- **RateLimitExceeded** (1 connections)
- **Keep public credentials and session traffic off cleartext HTTP. Only health…** (1 connections) — `aios/main.py`
- **Superadmin, owner of an active org (pixordigital), or org member.** (1 connections) — `aios/main.py`
- **Reject dashboard state-changing requests from external origins.** (1 connections) — `aios/main.py`
- **Resolve org for API requests and bind optional RLS DB context. RLS DB context…** (1 connections) — `aios/main.py`
- **Log every request with request id, method, path, status and duration.** (1 connections) — `aios/main.py`

## Relationships

- [Community 279](Community_279.md) (11 shared connections)
- [Community 424](Community_424.md) (3 shared connections)
- [Community 481](Community_481.md) (3 shared connections)
- [Community 197](Community_197.md) (2 shared connections)
- [Community 308](Community_308.md) (1 shared connections)
- [Community 435](Community_435.md) (1 shared connections)
- [Wizard Smoke Testing](Wizard_Smoke_Testing.md) (1 shared connections)
- [Community 1](Community_1.md) (1 shared connections)
- [Community 382](Community_382.md) (1 shared connections)
- [Community 504](Community_504.md) (1 shared connections)
- [Community 70](Community_70.md) (1 shared connections)
- [Community 130](Community_130.md) (1 shared connections)

## Source Files

- `aios/main.py`
- `docs/SECURITY_RELIABILITY_HARDENING.md`

## Audit Trail

- EXTRACTED: 49 (88%)
- INFERRED: 7 (12%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*