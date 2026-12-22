# Wizard Smoke Testing

> 97 nodes · cohesion 0.05

## Key Concepts

- **.select()** (216 connections) — `aios/core/memory.py`
- **test_wizard_smoke.py** (41 connections) — `tests/test_wizard_smoke.py`
- **_cookie_for()** (28 connections) — `tests/test_wizard_smoke.py`
- **AsyncClient** (26 connections)
- **asyncio** (26 connections)
- **ensure_business_setup()** (16 connections) — `aios/core/org_bootstrap.py`
- **br_enrich_leads_job()** (13 connections) — `aios/tasks/jobs.py`
- **org_bootstrap.py** (13 connections) — `aios/core/org_bootstrap.py`
- **TestBootstrap** (12 connections) — `tests/test_business_setup.py`
- **test_business_setup.py** (11 connections) — `tests/test_business_setup.py`
- **test_channel_save_stores_both_bindings()** (9 connections) — `tests/test_wizard_smoke.py`
- **schedule_on_deal()** (8 connections) — `aios/core/crm_service.py`
- **set_follow_up()** (8 connections) — `aios/core/crm_service.py`
- **ensure_business_team()** (8 connections) — `aios/core/org_bootstrap.py`
- **test_agent_run_persists_business_trace_in_audit()** (8 connections) — `tests/test_arvo_integration.py`
- **_org()** (8 connections) — `tests/test_business_setup.py`
- **test_agent_edit_shows_mode_shortcut_card()** (8 connections) — `tests/test_wizard_smoke.py`
- **test_agents_list_shows_mode_badges()** (8 connections) — `tests/test_wizard_smoke.py`
- **test_simple_inbox_send_persists_attendant_message()** (8 connections) — `tests/test_wizard_smoke.py`
- **_enqueue_prospect_deep_dive()** (7 connections) — `aios/tasks/jobs.py`
- **test_automation_credential_create_persists_encrypted()** (7 connections) — `tests/test_wizard_smoke.py`
- **test_automation_run_detail_renders()** (7 connections) — `tests/test_wizard_smoke.py`
- **test_clone_twice_numbers_copies_instead_of_colliding()** (7 connections) — `tests/test_wizard_smoke.py`
- **test_wizard_org_id_fix_303()** (7 connections) — `tests/test_wizard_smoke.py`
- **test_wizard_rejects_duplicate_agent_name()** (7 connections) — `tests/test_wizard_smoke.py`
- *... and 72 more nodes in this community*

## Relationships

- [Community 658](Community_658.md) (38 shared connections)
- [Community 230](Community_230.md) (19 shared connections)
- [Community 40](Community_40.md) (13 shared connections)
- [Community 245](Community_245.md) (12 shared connections)
- [Community 2](Community_2.md) (12 shared connections)
- [Community 182](Community_182.md) (11 shared connections)
- [Community 86](Community_86.md) (10 shared connections)
- [Community 9](Community_9.md) (10 shared connections)
- [Community 198](Community_198.md) (9 shared connections)
- [Service Authentication](Service_Authentication.md) (9 shared connections)
- [Community 354](Community_354.md) (7 shared connections)
- [Community 495](Community_495.md) (7 shared connections)

## Source Files

- `aios/core/autonomous_agent.py`
- `aios/core/crm_service.py`
- `aios/core/memory.py`
- `aios/core/org_bootstrap.py`
- `aios/tasks/jobs.py`
- `aios/tools/transcribe.py`
- `tests/test_arvo_integration.py`
- `tests/test_business_setup.py`
- `tests/test_wizard_smoke.py`

## Audit Trail

- EXTRACTED: 264 (52%)
- INFERRED: 239 (48%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*