# Community 344

> 19 nodes · cohesion 0.12

## Key Concepts

- **login_action()** (13 connections) — `aios/dashboard/app.py`
- **create_jwt_token()** (9 connections) — `aios/api/deps.py`
- **accept_invite()** (8 connections) — `aios/dashboard/app.py`
- **_is_allowlisted()** (7 connections) — `aios/api/auth.py`
- **test_login_next.py** (7 connections) — `tests/test_login_next.py`
- **_rate_limit()** (6 connections) — `aios/api/auth.py`
- **_safe_login_next()** (5 connections) — `aios/dashboard/app.py`
- **_verify_password()** (4 connections) — `aios/api/auth.py`
- **.test_accept_invite_wrong_email_rejected()** (4 connections) — `tests/test_security.py`
- **test_safe_login_next()** (3 connections) — `tests/test_login_next.py`
- **_get_redis()** (2 connections) — `aios/api/auth.py`
- **test_deep_link_survives_login()** (2 connections) — `tests/test_login_next.py`
- **test_login_next_open_redirect_rejected()** (2 connections) — `tests/test_login_next.py`
- **asyncio** (2 connections)
- **parametrize** (1 connections)
- **True only if the allowlist is configured AND contains this address. Distinct…** (1 connections) — `aios/api/auth.py`
- **Accept invite link from email.** (1 connections) — `aios/dashboard/app.py`
- **Post-login landing: same-site /dashboard path only. Deep links (Slack buttons →…** (1 connections) — `aios/dashboard/app.py`
- **Post-login deep-link landing (Slack buttons → /dashboard/crm etc.). Regression:…** (1 connections) — `tests/test_login_next.py`

## Relationships

- [Community 684](Community_684.md) (13 shared connections)
- [Community 504](Community_504.md) (11 shared connections)
- [Community 9](Community_9.md) (4 shared connections)
- [Community 2](Community_2.md) (2 shared connections)
- [Community 435](Community_435.md) (2 shared connections)
- [Community 197](Community_197.md) (2 shared connections)
- [Community 399](Community_399.md) (1 shared connections)
- [Community 38](Community_38.md) (1 shared connections)
- [Community 382](Community_382.md) (1 shared connections)
- [Wizard Smoke Testing](Wizard_Smoke_Testing.md) (1 shared connections)
- [Community 71](Community_71.md) (1 shared connections)

## Source Files

- `aios/api/auth.py`
- `aios/api/deps.py`
- `aios/dashboard/app.py`
- `tests/test_login_next.py`
- `tests/test_security.py`

## Audit Trail

- EXTRACTED: 57 (97%)
- INFERRED: 2 (3%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*