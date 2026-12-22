# Agent Type Testing

> 26 nodes · cohesion 0.11

## Key Concepts

- **AsyncClient** (11 connections)
- **TestAgentTypes** (7 connections) — `tests/test_agent_types.py`
- **TestAgentValidation** (6 connections) — `tests/test_agent_types.py`
- **parametrize** (5 connections)
- **.test_agent_type_has_template()** (4 connections) — `tests/test_agent_types.py`
- **.test_agent_type_message_flow()** (4 connections) — `tests/test_agent_types.py`
- **.test_agent_type_with_tools()** (4 connections) — `tests/test_agent_types.py`
- **.test_create_agent_type()** (4 connections) — `tests/test_agent_types.py`
- **.test_deploy_agent_type()** (4 connections) — `tests/test_agent_types.py`
- **.test_pro_plan_max_agents()** (3 connections) — `tests/test_agent_types.py`
- **.test_invalid_agent_type_rejected()** (3 connections) — `tests/test_agent_types.py`
- **.test_invalid_max_tokens_rejected()** (3 connections) — `tests/test_agent_types.py`
- **.test_invalid_temperature_rejected()** (3 connections) — `tests/test_agent_types.py`
- **.test_invalid_tool_rejected()** (3 connections) — `tests/test_agent_types.py`
- **Test each agent type with tool configuration.** (1 connections) — `tests/test_agent_types.py`
- **Pro plan should allow more agents.** (1 connections) — `tests/test_agent_types.py`
- **Test agent input validation.** (1 connections) — `tests/test_agent_types.py`
- **Invalid agent type should be rejected.** (1 connections) — `tests/test_agent_types.py`
- **Test each agent type can be created and deployed.** (1 connections) — `tests/test_agent_types.py`
- **Temperature outside 0-2 should be rejected.** (1 connections) — `tests/test_agent_types.py`
- **Max tokens outside 256-16384 should be rejected.** (1 connections) — `tests/test_agent_types.py`
- **Invalid tool should be rejected.** (1 connections) — `tests/test_agent_types.py`
- **Test creating each agent type.** (1 connections) — `tests/test_agent_types.py`
- **Test deploying each agent type.** (1 connections) — `tests/test_agent_types.py`
- **Test each agent type gets template defaults (except custom which is blank).** (1 connections) — `tests/test_agent_types.py`
- *... and 1 more nodes in this community*

## Relationships

- [Community 740](Community_740.md) (4 shared connections)

## Source Files

- `tests/test_agent_types.py`

## Audit Trail

- EXTRACTED: 40 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*