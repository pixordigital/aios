# Agent Responsibility Map — orphan features from the audit

Scope: features found orphan (code exists, no production caller, not tied to any
agent workflow). For each: responsible agent(s) per fleet domain, wiring status,
evidence.

Status: wired = reachable from agent tools/API; partial = only via shared tools
(e.g. `sql_query`); none/dead = no responsible agent found (tests only or
superseded).

| # | Feature | Responsible agent(s) | Status | Evidence |
|---|---|---|---|---|
| 1 | CRM: accounts/contacts/deals/interactions/360/goals (`aios/api/crm2.py`), crm_* tools (`aios/tools/crm.py`), crm_intelligence (`aios/core/crm_intelligence.py`), crm_handoff (`aios/core/crm_handoff.py`), crm_internal adapter | sales-sdr, sales-closer, sales-manager, Manager Cs, Revops, Media Manager, Orchestrator Business | wired | `aios/tools/crm.py:761-768` registers `crm_*` in TOOL_REGISTRY; `aios/core/tools.py:34` allow-lists `aios.tools.crm`; `aios/api/router.py:74` includes crm router; `aios/api/crm2.py:7` imports crm_intelligence; `aios/core/lia.py:225`, `aios/tasks/jobs.py:455`, `aios/core/adapters/crm_internal.py:158` use crm_intelligence/crm_handoff |
| 2 | Funnels: `SalesFunnel`, `FunnelInsight`, `SalesPipelineAssessment` (`aios/db/models.py:919,947,958`) | sales-sdr, sales-closer, sales-manager, Data Analyst, Data Scientist, Revops, Orchestrator Business | partial | Models docstring L925-927: Sales owns stage ladder; Data team reads funnel and posts findings. No dedicated tool; responsible agents got `sql_query` (TOOL_ADDITIONS + template edits) for read-only SQL access |
| 3 | `SalesPipeline` (`aios/core/sales_pipeline.py`) | sales-sdr, sales-closer, sales-manager, Revops | partial | No dedicated tool; no production import; responsible agents carry `sql_query` (row 2) |
| 4 | ProspectingAgent (`aios/core/prospecting_agent.py`) | 'Prospector de Leads', lead_finder, sdr (watchwords source) | wired | 'Prospector de Leads' carries `lead_save`/`lead_list` (`aios/tools/leads.py:305-306`); sdr/lead_finder prompts mention watchwords (`aios/core/sdr_prompt.py:39,49`) |
| 5 | `business_loop` | none (closest: closer) | dead | Tests only: `tests/test_business_loop.py`; superseded by business run engine |
| 6 | `goal_planner` (`plan_from_goal`) | mission flow (mission_orchestrator) | wired | `aios/core/mission_orchestrator.py:172-176` calls `plan_from_goal`; closest domain wording: sdr/closer GPCT Goals |
| 7 | `business_capabilities` (`capability_matrix`, `check_capability`) | none (closest: Revops) | dead | Tests only: `tests/test_business_capabilities.py`; no production caller |
| 8 | `mcp_business_os` | none (closest: support/revops by command semantics) | dead | No callers; only `tests/test_mcp_business_os.py` |
| 9 | `business_safety` | none (closest: team_managers/car_dealership) | dead/scaffold | Tests only; superseded by `aios/core/action_policy.py` |
| 9b | `business_approval` | deal_auditor, pricing_guardian | dead/scaffold | Tests only; runner-up human_auditor, car_dealership, team_managers |
| 9c | `business_observability` | performance_watcher | dead/scaffold | Tests only; runner-up revops, data_scientist |
| 9d | `business_hitl_policy` | pricing_guardian, deal_auditor | dead/scaffold | Tests only; runner-up closer, team_managers |
| 10 | `model_catalog_sync` (`aios/core/model_catalog_sync.py`) | none (closest: performance_watcher, backend) | none | Only consumer: `scripts/sync_model_catalog.py:15` |

Open gaps (no dedicated tool; read-only via `sql_query` only):
- Funnels (#2) and `SalesPipeline` (#3) have no dedicated agent tool; responsible agents (sales-sdr, sales-closer, sales-manager, revops, Data Analyst, Data Scientist, Orchestrator Business) got `sql_query` added (TOOL_ADDITIONS + template edits) for read-only SQL access to the tables.
- Prod activation of responsible agents is blocked on live probe: no real LLM API key exists in this environment (local `.env` has placeholder `AIOS_OPENROUTER_API_KEY=your-openrouter-api-key-here`; Coolify app env `AIOS_OPENROUTER_API_KEY` is empty; no key found in files/history/DB). `scripts/deploy_agents.py --apply --agent sales-sdr` → probe error `provider call failed: OpenRouter auth failed`; status stays `draft`. StageManifest gap was fixed: 30 stage.yaml seeded under `data/tenants/<org>/workspaces/...`; `_static_checks` for sales-sdr/sales-closer/sales-manager now passes. Next: user provides real key, then `source /tmp/opencode/dbenv.sh && python scripts/deploy_agents.py --org-id 8c4f36ec-14f1-494d-91dd-c3366b9523ee --backup /tmp/opencode/agents_before.json --agent <agent> --apply`.
