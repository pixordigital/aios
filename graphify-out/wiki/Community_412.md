# Community 412

> 80 nodes · cohesion 0.06

## Key Concepts

- **uuid** (86 connections)
- **WorkflowEngine** (55 connections) — `aios/core/workflow.py`
- **workflow.py** (49 connections) — `aios/core/workflow.py`
- **StageManifest** (43 connections) — `aios/icm/contracts.py`
- **WorkflowRun** (42 connections) — `aios/db/models.py`
- **._execute_node()** (33 connections) — `aios/core/workflow.py`
- **.run()** (25 connections) — `aios/core/workflow.py`
- **WorkflowDef** (23 connections) — `aios/core/workflow.py`
- **test_e2e_icm_resume.py** (19 connections) — `tests/test_e2e_icm_resume.py`
- **WorkflowResult** (18 connections) — `aios/core/workflow.py`
- **test_workflow_cost_attribution.py** (18 connections) — `tests/test_workflow_cost_attribution.py`
- **webhook_dispatch()** (17 connections) — `aios/api/automations.py`
- **workflow_run_job()** (14 connections) — `aios/tasks/jobs.py`
- **resume_run()** (13 connections) — `aios/api/workflows.py`
- **test_workflow_process_conformance.py** (13 connections) — `tests/test_workflow_process_conformance.py`
- **test_workflow_explicit_preapproved_populates_icm_approval()** (10 connections) — `tests/test_e2e_icm_resume.py`
- **test_workflow_generic_preapproved_does_not_authorize_icm()** (9 connections) — `tests/test_e2e_icm_resume.py`
- **test_agent_node_charges_actual_runtime_cost()** (9 connections) — `tests/test_workflow_cost_attribution.py`
- **test_agent_node_refuses_when_stage_call_ceiling_spent()** (9 connections) — `tests/test_workflow_cost_attribution.py`
- **test_retry_count_is_honored()** (9 connections) — `tests/test_workflow_guardrails.py`
- **test_workflow_lease.py** (9 connections) — `tests/test_workflow_lease.py`
- **4. What the repository can actually do today** (9 connections) — `docs/TRANSFORMATION/REPOSITORY_BASELINE.md`
- **_acquire_run_lease()** (8 connections) — `aios/core/workflow.py`
- **test_e2e_icm_output_schema_failure_fails_node()** (8 connections) — `tests/test_e2e_icm_resume.py`
- **test_e2e_icm_resume_idempotent_stage_attempts()** (8 connections) — `tests/test_e2e_icm_resume.py`
- *... and 55 more nodes in this community*

## Relationships

- [Community 89](Community_89.md) (42 shared connections)
- [Community 495](Community_495.md) (39 shared connections)
- [Community 71](Community_71.md) (20 shared connections)
- [Community 93](Community_93.md) (13 shared connections)
- [Community 48](Community_48.md) (11 shared connections)
- [Community 9](Community_9.md) (9 shared connections)
- [Community 658](Community_658.md) (9 shared connections)
- [Community 40](Community_40.md) (7 shared connections)
- [Community 29](Community_29.md) (7 shared connections)
- [Community 4](Community_4.md) (7 shared connections)
- [Community 504](Community_504.md) (6 shared connections)
- [Community 215](Community_215.md) (6 shared connections)

## Source Files

- `aios/api/automations.py`
- `aios/api/workflows.py`
- `aios/core/workflow.py`
- `aios/db/models.py`
- `aios/icm/contracts.py`
- `aios/icm/dedupe_model.py`
- `aios/tasks/jobs.py`
- `docs/TRANSFORMATION/REPOSITORY_BASELINE.md`
- `tests/test_e2e_icm_resume.py`
- `tests/test_workflow_cost_attribution.py`
- `tests/test_workflow_guardrails.py`
- `tests/test_workflow_lease.py`
- `tests/test_workflow_process_conformance.py`
- `tests/test_workflow_resume_icm.py`

## Audit Trail

- EXTRACTED: 418 (81%)
- INFERRED: 96 (19%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*