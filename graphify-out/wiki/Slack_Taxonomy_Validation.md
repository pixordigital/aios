# Slack Taxonomy Validation

> 23 nodes · cohesion 0.14

## Key Concepts

- **test_slack_taxonomy.py** (12 connections) — `tests/test_slack_taxonomy.py`
- **TaxonomyError** (9 connections) — `aios/governance/slack_taxonomy.py`
- **validate_channel()** (9 connections) — `aios/governance/slack_taxonomy.py`
- **slack_taxonomy.py** (7 connections) — `aios/governance/slack_taxonomy.py`
- **migration_steps()** (5 connections) — `aios/governance/slack_taxonomy.py`
- **slack_may_become_decision()** (5 connections) — `aios/governance/slack_taxonomy.py`
- **get** (5 connections)
- **validate()** (4 connections) — `aios/api/slack.py`
- **test_no_agent_channels()** (4 connections) — `tests/test_slack_taxonomy.py`
- **test_unknown_channel_rejected()** (4 connections) — `tests/test_slack_taxonomy.py`
- **guardrails()** (3 connections) — `aios/api/slack.py`
- **steps()** (3 connections) — `aios/api/slack.py`
- **system_of_record()** (2 connections) — `aios/api/slack.py`
- **taxonomy()** (2 connections) — `aios/api/slack.py`
- **test_known_channels_validate()** (2 connections) — `tests/test_slack_taxonomy.py`
- **test_restricted_areas_present_and_migration_gated()** (2 connections) — `tests/test_slack_taxonomy.py`
- **test_slack_never_becomes_the_decision_record()** (2 connections) — `tests/test_slack_taxonomy.py`
- **post** (1 connections)
- **ValueError** (1 connections)
- **Slack workspace taxonomy as data, not as a second source of truth. Slack…** (1 connections) — `aios/governance/slack_taxonomy.py`
- **Channel name or area violates the convention.** (1 connections) — `aios/governance/slack_taxonomy.py`
- **Names must be prefixed by their area and must never create an agent channel.** (1 connections) — `aios/governance/slack_taxonomy.py`
- **Slack taxonomy is a proposal; no structural change without an approved map.** (1 connections) — `tests/test_slack_taxonomy.py`

## Relationships

- [Community 382](Community_382.md) (10 shared connections)
- [Community 71](Community_71.md) (3 shared connections)
- [Community 495](Community_495.md) (1 shared connections)

## Source Files

- `aios/api/slack.py`
- `aios/governance/slack_taxonomy.py`
- `tests/test_slack_taxonomy.py`

## Audit Trail

- EXTRACTED: 47 (94%)
- INFERRED: 3 (6%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*