# Team Management Testing

> 22 nodes · cohesion 0.13

## Key Concepts

- **AsyncClient** (9 connections)
- **test_teams.py** (7 connections) — `tests/test_teams.py`
- **TestTeams** (6 connections) — `tests/test_teams.py`
- **TestTeamManagerRequired** (5 connections) — `tests/test_teams.py`
- **TestTeamListRobust** (3 connections) — `tests/test_teams.py`
- **.test_manager_from_other_org_rejected()** (3 connections) — `tests/test_teams.py`
- **.test_team_with_manager_accepted()** (3 connections) — `tests/test_teams.py`
- **.test_team_without_manager_rejected()** (3 connections) — `tests/test_teams.py`
- **.test_assign_agents_to_team()** (3 connections) — `tests/test_teams.py`
- **.test_delete_team()** (3 connections) — `tests/test_teams.py`
- **.test_get_team()** (3 connections) — `tests/test_teams.py`
- **.test_list_teams_returns_safe_shape()** (2 connections) — `tests/test_teams.py`
- **.test_create_team()** (2 connections) — `tests/test_teams.py`
- **.test_list_teams()** (2 connections) — `tests/test_teams.py`
- **With agents in the org, creating a manager-less team must fail.** (1 connections) — `tests/test_teams.py`
- **Test assigning agents to team.** (1 connections) — `tests/test_teams.py`
- **GET /api/teams must never 500; safe minimal shape.** (1 connections) — `tests/test_teams.py`
- **Supplying a valid manager satisfies the rule.** (1 connections) — `tests/test_teams.py`
- **A manager id that does not exist must not be accepted.** (1 connections) — `tests/test_teams.py`
- **Every team must have a manager.** (1 connections) — `tests/test_teams.py`
- **Test getting a single team.** (1 connections) — `tests/test_teams.py`
- **Test deleting a team.** (1 connections) — `tests/test_teams.py`

## Relationships

- [Community 658](Community_658.md) (2 shared connections)
- [Community 2](Community_2.md) (1 shared connections)
- [Community 364](Community_364.md) (1 shared connections)

## Source Files

- `tests/test_teams.py`

## Audit Trail

- EXTRACTED: 33 (100%)
- INFERRED: 0 (0%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*