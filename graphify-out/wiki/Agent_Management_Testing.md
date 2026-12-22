# Agent Management Testing

> 25 nodes · cohesion 0.12

## Key Concepts

- **AsyncClient** (12 connections)
- **TestAgents** (10 connections) — `tests/test_agents.py`
- **TestAgentArchiveReduction** (7 connections) — `tests/test_agents.py`
- **test_agents.py** (4 connections) — `tests/test_agents.py`
- **.test_put_activation_requires_model()** (3 connections) — `tests/test_agents.py`
- **.test_autonomy_gate_requires_contract_and_supervision()** (3 connections) — `tests/test_agents.py`
- **.test_delete_agent()** (3 connections) — `tests/test_agents.py`
- **.test_deploy_agent()** (3 connections) — `tests/test_agents.py`
- **.test_get_agent()** (3 connections) — `tests/test_agents.py`
- **.test_stop_agent()** (3 connections) — `tests/test_agents.py`
- **.test_unauthorized_access()** (3 connections) — `tests/test_agents.py`
- **.test_update_agent()** (3 connections) — `tests/test_agents.py`
- **.test_create_agent_duplicate_name_conflicts()** (2 connections) — `tests/test_agents.py`
- **.test_delete_archives_and_reduces_count()** (2 connections) — `tests/test_agents.py`
- **.test_create_agent()** (2 connections) — `tests/test_agents.py`
- **.test_list_agents()** (2 connections) — `tests/test_agents.py`
- **Test deleting an agent.** (1 connections) — `tests/test_agents.py`
- **Test deploying an agent.** (1 connections) — `tests/test_agents.py`
- **Test stopping an agent.** (1 connections) — `tests/test_agents.py`
- **Test that unauthenticated requests fail.** (1 connections) — `tests/test_agents.py`
- **DELETE soft-archives (no FK break); list excludes archived by default.** (1 connections) — `tests/test_agents.py`
- **PUT status->active is the unprobed activation path: modelless activation (or…** (1 connections) — `tests/test_agents.py`
- **Test getting a single agent.** (1 connections) — `tests/test_agents.py`
- **Test updating an agent.** (1 connections) — `tests/test_agents.py`
- **Explicit autonomous grant needs written contract + supervised evidence.** (1 connections) — `tests/test_agents.py`

## Relationships

- [Community 658](Community_658.md) (3 shared connections)
- [Community 364](Community_364.md) (1 shared connections)

## Source Files

- `tests/test_agents.py`

## Audit Trail

- EXTRACTED: 38 (97%)
- INFERRED: 1 (3%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*