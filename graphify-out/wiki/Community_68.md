# Community 68

> 33 nodes · cohesion 0.09

## Key Concepts

- **resolve_locale()** (22 connections) — `aios/core/org_settings.py`
- **workday_job()** (21 connections) — `aios/tasks/jobs.py`
- **org_settings.py** (17 connections) — `aios/core/org_settings.py`
- **org_workday_enabled()** (16 connections) — `aios/core/workday.py`
- **_send_budget_alert()** (12 connections) — `aios/core/limits.py`
- **settings_page()** (12 connections) — `aios/dashboard/app.py`
- **SendEmailTool** (11 connections) — `aios/tools/send_email.py`
- **_send_quota_alert()** (11 connections) — `aios/core/limits.py`
- **settings_save()** (8 connections) — `aios/dashboard/app.py`
- **all_org_secrets()** (7 connections) — `aios/core/org_settings.py`
- **settings_language()** (7 connections) — `aios/dashboard/app.py`
- **get_org_locale()** (6 connections) — `aios/core/org_settings.py`
- **normalize_locale()** (6 connections) — `aios/core/org_settings.py`
- **TestOrgSwitch** (5 connections) — `tests/test_workday_board.py`
- **_send_confirmation_email()** (5 connections) — `aios/api/schedule.py`
- **get_org_locale_async()** (5 connections) — `aios/core/org_settings.py`
- **.run()** (5 connections) — `aios/tools/send_email.py`
- **._smtp_config()** (5 connections) — `aios/tools/send_email.py`
- **.test_junk_is_not_truthy()** (4 connections) — `tests/test_workday_board.py`
- **.test_off_by_default()** (4 connections) — `tests/test_workday_board.py`
- **mask_key()** (3 connections) — `aios/core/org_settings.py`
- **.test_a_real_true_enables()** (3 connections) — `tests/test_workday_board.py`
- **quota_alert_job()** (2 connections) — `aios/tasks/jobs.py`
- **Best-effort attendee confirmation; never fails the booking.** (1 connections) — `aios/api/schedule.py`
- **Mirror of _send_quota_alert for monetary budgets. Dedups once per day per…** (1 connections) — `aios/core/limits.py`
- *... and 8 more nodes in this community*

## Relationships

- [Community 684](Community_684.md) (18 shared connections)
- [Community 40](Community_40.md) (11 shared connections)
- [Community 1](Community_1.md) (10 shared connections)
- [Community 658](Community_658.md) (9 shared connections)
- [Community 435](Community_435.md) (9 shared connections)
- [Community 733](Community_733.md) (5 shared connections)
- [Community 60](Community_60.md) (5 shared connections)
- [Community 5](Community_5.md) (4 shared connections)
- [Community 50](Community_50.md) (3 shared connections)
- [Community 178](Community_178.md) (3 shared connections)
- [Community 382](Community_382.md) (3 shared connections)
- [Community 197](Community_197.md) (3 shared connections)

## Source Files

- `aios/api/schedule.py`
- `aios/core/limits.py`
- `aios/core/org_settings.py`
- `aios/core/workday.py`
- `aios/dashboard/app.py`
- `aios/tasks/jobs.py`
- `aios/tools/send_email.py`
- `tests/test_workday_board.py`

## Audit Trail

- EXTRACTED: 135 (84%)
- INFERRED: 25 (16%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*