"""DAG workflow engine — directed graphs of agent/tool nodes.

Pattern: define workflow as graph, engine executes nodes respecting
dependencies, supports conditional branching and parallel fan-out.

ponytail: in-process executor. Add distributed execution (Celery/Temporal)
when workflows span processes.
"""

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import text, update

from aios.core.agent import AgentRuntime

from typing import TYPE_CHECKING, Any
if TYPE_CHECKING:
    from aios.core.autonomous_agent import AutonomousAgent

logger = logging.getLogger(__name__)


@dataclass
class WorkflowNode:
    id: str
    agent_id: str | None = None  # None = static tool call
    tool_name: str | None = None
    tool_args: dict = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)  # node ids
    condition: str | None = None  # opt: python expr on previous results
    output_key: str = "result"  # key in shared context
    timeout: float = 60.0
    on_failure: str = "fail"
    retry_count: int = 0
    stage_id: str | None = None
    workspace_id: str | None = None
    stage_manifest: Any = None


@dataclass
class WorkflowDef:
    """Workflow definition — reused across runs."""

    id: str
    name: str
    nodes: dict[str, WorkflowNode] = field(default_factory=dict)
    entry_node: str | None = None
    timeout: float = 120.0


class WorkflowResult:
    def __init__(self):
        self.outputs: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        self.node_status: dict[str, str] = {}  # pending/running/done/skipped/failed

    def ok(self) -> bool:
        return not bool(self.errors)


class WorkflowPlanner:
    """LLM Planner — decompose goal into subtasks (HITL: Planner pattern)."""
    async def plan(self, goal: str, available_tools: list[str] | None = None) -> list[dict]:
        try:
            from aios.core.providers import get_provider
            llm = get_provider("openai/gpt-4o-mini")
            tools_str = ", ".join(available_tools or ["calculator", "web_search", "sql_query"])
            resp = await llm.chat_retry(
                messages=[
                    {"role": "system", "content": f"Você é Planner. Quebre o objetivo em 2-4 subtarefas sequenciais. Ferramentas disponíveis: {tools_str}. Responda JSON com tasks."},
                    {"role": "user", "content": goal},
                ],
                model="openai/gpt-4o-mini",
                temperature=0.5,
                max_tokens=500,
            )
            import json
            data = json.loads(resp.get("content", "{}"))
            return data.get("tasks", [])[:4]
        except Exception:
            return [{"id": "t1", "tool": "calculator", "desc": goal}]

# ESAA: Event Sourcing for Autonomous Agents — append-only log
async def _esaa_append(team_id: str, event: dict):
    """Append event to team's activity log (ESAA)."""
    try:
        from aios.db.engine import async_session
        from aios.db.models import Team as TeamModel
        import time
        async with async_session() as sess:
            team = await sess.get(TeamModel, team_id)
            if team:
                data = dict(team.extra_data or {})
                log = list(data.get("_activity_log", []))
                event["ts"] = time.time()
                log.append(event)
                # Keep last 100 events
                data["_activity_log"] = log[-100:]
                # Also maintain blackboard as materialized view
                data["_blackboard"] = {e["key"]: e["value"] for e in log if e.get("type") == "blackboard" and e.get("key")}
                team.extra_data = data
                await sess.commit()
    except Exception:
        pass


_ORG_SEMAPHORES: dict[str, asyncio.Semaphore] = {}

_LEASE_KEY = "_lease"


class WorkflowLeaseError(RuntimeError):
    """Another worker holds this run's lease."""


def _lease_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _lease_live(lease: dict) -> bool:
    try:
        return datetime.fromisoformat(str(lease.get("expires_at") or "")) > _lease_now()
    except ValueError:
        return False


async def _acquire_run_lease(run_id: str, owner: str, ttl_seconds: float) -> bool:
    """CAS on updated_at. Two workers cannot both own one workflow run."""
    from aios.db.engine import async_session
    from aios.db.models import WorkflowRun

    for _ in range(2):
        async with async_session() as sess:
            run = await sess.get(WorkflowRun, run_id)
            if run is None:
                return False
            inputs = dict(run.inputs or {})
            lease = inputs.get(_LEASE_KEY) if isinstance(inputs.get(_LEASE_KEY), dict) else {}
            if lease.get("owner") and lease.get("owner") != owner and _lease_live(lease):
                return False
            previous_updated = run.updated_at
            inputs[_LEASE_KEY] = {
                "owner": owner,
                "expires_at": (_lease_now() + timedelta(seconds=max(1, ttl_seconds))).isoformat(),
            }
            result = await sess.execute(
                update(WorkflowRun)
                .where(WorkflowRun.id == run_id, WorkflowRun.updated_at == previous_updated)
                .values(inputs=inputs)
            )
            await sess.commit()
            if result.rowcount == 1:
                return True
    return False


async def _release_run_lease(run_id: str, owner: str) -> None:
    from aios.db.engine import async_session
    from aios.db.models import WorkflowRun

    try:
        async with async_session() as sess:
            run = await sess.get(WorkflowRun, run_id)
            if run is None:
                return
            inputs = dict(run.inputs or {})
            lease = inputs.get(_LEASE_KEY) if isinstance(inputs.get(_LEASE_KEY), dict) else {}
            if lease.get("owner") != owner:
                return
            inputs.pop(_LEASE_KEY, None)
            run.inputs = inputs
            await sess.commit()
    except Exception:
        logger.debug("WorkflowRun lease release failed", exc_info=True)


def _get_org_semaphore(org_id: str, limit: int = 8) -> asyncio.Semaphore:
    if org_id not in _ORG_SEMAPHORES:
        _ORG_SEMAPHORES[org_id] = asyncio.Semaphore(limit)
    return _ORG_SEMAPHORES[org_id]


class WorkflowEngine:
    """Execute DAG workflows. Parallel where dependencies allow."""

    def __init__(self, db_session_factory=None):
        self._db_factory = db_session_factory

    async def run(
        self,
        workflow: WorkflowDef,
        conv_id: str,
        initial_input: str,
        resume_outputs: dict | None = None,
        resume_status: dict | None = None,
        require_lease: bool = False,
        lease_ttl: float = 300.0,
    ) -> WorkflowResult:
        lease_owner = uuid.uuid4().hex if require_lease else None
        result = WorkflowResult()
        shared = {"initial_input": initial_input}
        if resume_outputs:
            result.outputs = dict(resume_outputs)
            shared.update(resume_outputs)
        if resume_status:
            result.node_status = dict(resume_status)
        ready: asyncio.Queue[str] = asyncio.Queue()
        pending = set(workflow.nodes.keys())
        dependents_map = {}
        for nid, node in workflow.nodes.items():
            for dep in getattr(node, "depends_on", []) or []:
                dependents_map.setdefault(dep, []).append(nid)
        if resume_status:
            for nid, st in resume_status.items():
                if st == "done" and nid in pending:
                    pending.discard(nid)
                    node = workflow.nodes.get(nid)
                    if node and resume_outputs and nid in resume_outputs:
                        shared[node.output_key] = resume_outputs[nid]
            try:
                from aios.icm.checkpoint import invalidate_dependents

                for nid, st in resume_status.items():
                    if st != "done":
                        for dep in invalidate_dependents(nid, dependents_map):
                            if dep in pending:
                                result.node_status[dep] = "pending"
            except Exception:
                pass
        running: dict[str, asyncio.Task] = {}
        run_id: str | None = None
        org_id_hint = ""

        async def _persist(status: str | None = None):
            if not run_id:
                return
            try:
                from aios.db.engine import async_session
                from aios.db.models import WorkflowRun

                async with async_session() as sess:
                    try:
                        await sess.execute(
                            text("SELECT pg_try_advisory_xact_lock(:k)"),
                            {"k": abs(hash(workflow.id)) % 2147483647},
                        )
                    except Exception:
                        pass
                    run = await sess.get(WorkflowRun, run_id)
                    if run:
                        if status:
                            run.status = status
                        run.node_status = dict(result.node_status)
                        run.outputs = dict(result.outputs)
                        if lease_owner:
                            inputs = dict(run.inputs or {})
                            lease = inputs.get(_LEASE_KEY) if isinstance(inputs.get(_LEASE_KEY), dict) else {}
                            if lease.get("owner") == lease_owner:
                                inputs[_LEASE_KEY] = {
                                    "owner": lease_owner,
                                    "expires_at": (
                                        _lease_now() + timedelta(seconds=max(1, lease_ttl))
                                    ).isoformat(),
                                }
                                run.inputs = inputs
                        if result.errors:
                            run.error = json.dumps(result.errors)[:4000]
                        try:
                            total = sum(len(str(v)) for v in result.outputs.values())
                            run.tokens = total // 4
                            from aios.core.tracing import estimate_cost

                            # Stage provenance carries what the adapters actually
                            # spent. Length-based guessing understated paid runs.
                            stage_costs = []
                            for _k, _v in result.outputs.items():
                                if not _k.endswith("_icm_provenance"):
                                    continue
                                if isinstance(_v, str):
                                    try:
                                        _v = json.loads(_v)
                                    except Exception:
                                        continue
                                if isinstance(_v, dict):
                                    stage_costs.append(float(_v.get("cost_usd") or 0))
                            run.cost_usd = (
                                round(sum(stage_costs), 6)
                                if stage_costs
                                else estimate_cost("openai/gpt-4o-mini", run.tokens)
                            )
                        except Exception:
                            pass
                        await sess.commit()
            except Exception:
                logger.debug("WorkflowRun persist failed", exc_info=True)

        try:
            from aios.db.engine import async_session
            from aios.db.models import WorkflowRun

            async with async_session() as sess:
                existing = None
                try:
                    existing = await sess.get(WorkflowRun, conv_id)
                except Exception:
                    pass
                if existing and existing.workflow_id == workflow.id:
                    run_id = existing.id
                    org_id_hint = existing.org_id
                    existing.status = "running"
                    previous_inputs = dict(existing.inputs or {})
                    existing.inputs = {"input": initial_input}
                    if isinstance(previous_inputs.get(_LEASE_KEY), dict):
                        existing.inputs[_LEASE_KEY] = previous_inputs[_LEASE_KEY]
                    # A retry re-derives from persisted state. Resetting every
                    # node to pending re-ran completed nodes and re-fired side
                    # effects, so keep the caller's resume state when given.
                    existing.node_status = (
                        dict(resume_status)
                        if resume_status
                        else {nid: "pending" for nid in workflow.nodes}
                    )
                    await sess.commit()
                else:
                    run_id = str(uuid.uuid4())
                    try:
                        wf_org = None
                        from aios.db.models import Workflow as WFModel

                        wf = await sess.get(WFModel, workflow.id)
                        if wf:
                            wf_org = wf.org_id
                            org_id_hint = wf_org
                    except Exception:
                        pass
                    nr = WorkflowRun(
                        id=run_id,
                        workflow_id=workflow.id,
                        org_id=org_id_hint or "unknown",
                        conversation_id=conv_id,
                        status="running",
                        inputs={"input": initial_input},
                        outputs={},
                        node_status={nid: "pending" for nid in workflow.nodes},
                    )
                    sess.add(nr)
                    await sess.commit()
        except Exception:
            logger.debug("WorkflowRun create failed", exc_info=True)

        if lease_owner:
            if not run_id or not await _acquire_run_lease(run_id, lease_owner, lease_ttl):
                raise WorkflowLeaseError(f"workflow run {run_id} is leased by another worker")

        shared.setdefault("org_id", org_id_hint)

        # Async offload lives in aios.tasks.jobs.workflow_run_job, enqueued by
        # the API layer. A "workflow_checkpoint" enqueue used to sit here, but it
        # imported a name that does not exist and named a job that is not
        # registered, so it raised on every run and the except-pass hid it.
        for nid, node in workflow.nodes.items():
            if nid not in pending:
                result.node_status[nid] = result.node_status.get(nid, "done")
                continue
            result.node_status[nid] = "pending"
            if not node.depends_on or all(d not in pending for d in node.depends_on):
                await ready.put(nid)
                result.node_status[nid] = "ready"

        try:
            async with asyncio.timeout(workflow.timeout):
                while pending or running:
                    while not ready.empty():
                        nid = await ready.get()
                        if nid in running or nid not in pending:
                            continue
                        node = workflow.nodes[nid]
                        task = asyncio.create_task(
                            self._execute_node(node, conv_id, shared, result)
                        )
                        running[nid] = task

                    if not running:
                        if pending:
                            logger.warning(
                                "Workflow %s deadlock: pending=%s",
                                workflow.id,
                                pending,
                            )
                            for nid in list(pending):
                                result.node_status[nid] = "blocked"
                        break

                    done, _ = await asyncio.wait(
                        running.values(),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for d in done:
                        nid = next(k for k, v in running.items() if v is d)
                        running.pop(nid)
                        pending.discard(nid)
                        # Looked up fresh: `node` here used to be a stale binding
                        # leaked from the dispatch loop above, so a completed
                        # task's result was attributed to whichever node ran last.
                        node = workflow.nodes.get(nid)
                        if node is None:
                            continue
                        try:
                            node_result = d.result()
                            if node_result.ok:
                                shared[node.output_key] = node_result.outputs.get(
                                    node.id, ""
                                )
                            for nid2, node2 in workflow.nodes.items():
                                if nid in node2.depends_on and nid2 in pending:
                                    deps_done = all(
                                        d not in pending for d in node2.depends_on
                                    )
                                    if deps_done:
                                        await ready.put(nid2)
                            await _persist()
                        except Exception as e:
                            node = workflow.nodes.get(nid)
                            on_fail = getattr(node, "on_failure", "fail") if node else "fail"
                            if on_fail == "continue":
                                logger.warning("Workflow node %s failed but on_failure=continue: %s", nid, e)
                                result.node_status[nid] = "failed_continue"
                                result.errors.pop(nid, None)
                                for nid2, node2 in workflow.nodes.items():
                                    if nid in node2.depends_on and nid2 in pending:
                                        if all(d not in pending for d in node2.depends_on):
                                            await ready.put(nid2)
                            else:
                                logger.exception("Workflow node %s failed", nid)
                                result.errors[nid] = str(e)
                                result.node_status[nid] = "failed"
                            await _persist()

            for nid in pending:
                if result.node_status.get(nid) in ("pending", "ready"):
                    result.node_status[nid] = "skipped"

        except (TimeoutError, asyncio.TimeoutError):
            for nid, task in running.items():
                task.cancel()
                result.errors[nid] = "workflow timeout"
                result.node_status[nid] = "failed"

        try:
            from aios.governance.process_conformance import check_conformance

            attempts = result.outputs.get("_icm_stage_attempts") or {}
            if isinstance(attempts, str):
                try:
                    attempts = json.loads(attempts)
                except Exception:
                    attempts = {}
            approvals_required = 0
            tools_allowed: list[str] = []
            tools_used: list[str] = []
            not_executed = {"pending", "ready", "skipped"}
            for node in workflow.nodes.values():
                manifest = getattr(node, "stage_manifest", None)
                if isinstance(manifest, dict):
                    required = bool(manifest.get("approval_required") or manifest.get("side_effects"))
                    allowed = list(manifest.get("allowed_tools") or [])
                else:
                    required = bool(getattr(manifest, "approval_required", False) or getattr(manifest, "side_effects", False))
                    allowed = list(getattr(manifest, "allowed_tools", None) or [])
                approvals_required += int(required)
                if node.tool_name and allowed and result.node_status.get(node.id) not in not_executed:
                    tools_allowed.extend(allowed)
                    tools_used.append(node.tool_name)
            approvals_done = sum(
                1 for a in attempts.values()
                if isinstance(a, dict) and a.get("approval_id")
            )
            limit_words = ("budget", "limit", "ceiling", "quota")
            limits_hit = any(
                any(w in str(e).lower() for w in limit_words)
                for e in result.errors.values()
            )
            deviation, findings = check_conformance(
                steps_expected=list(workflow.nodes),
                steps_executed=[
                    nid for nid, st in result.node_status.items() if st not in not_executed
                ],
                approvals_required=approvals_required,
                approvals_done=approvals_done,
                tools_allowed=tools_allowed or None,
                tools_used=tools_used or None,
                limits_exceeded=limits_hit,
                outputs_valid=all(
                    nid in result.outputs
                    for nid, st in result.node_status.items() if st == "done"
                ),
                exception_occurred=bool(result.errors),
                escalated=bool(shared.get("escalated")),
            )
            result.outputs["_process_conformance"] = json.dumps(
                {"deviation": deviation, "findings": findings}
            )
        except Exception as e:
            logger.warning("Process conformance check failed: %s", e)

        await _persist("done" if result.ok() else "failed")
        if run_id and lease_owner:
            await _release_run_lease(run_id, lease_owner)
        return result

    async def _execute_node(
        self,
        node: WorkflowNode,
        conv_id: str,
        shared: dict,
        result: WorkflowResult,
    ) -> WorkflowResult:
        """Execute single node — either agent run or tool call."""
        result.node_status[node.id] = "running"
        if node.condition:
            try:
                import ast

                tree = ast.parse(node.condition, mode="eval")
                for n in ast.walk(tree):
                    if isinstance(n, (ast.Import, ast.ImportFrom, ast.Call)):
                        if (
                            isinstance(n, ast.Call)
                            and isinstance(n.func, ast.Name)
                            and n.func.id
                            in ("__import__", "eval", "exec", "open", "compile")
                        ):
                            raise ValueError("blocked")
                if not eval(
                    compile(tree, "<cond>", "eval"),
                    {"__builtins__": {}},
                    {"shared": shared, "outputs": result.outputs},
                ):
                    result.node_status[node.id] = "skipped"
                    return result
            except ValueError as e:
                logger.warning("Workflow condition blocked %s: %s", node.id, e)
                result.node_status[node.id] = "skipped"
                return result
            except Exception as e:
                logger.warning("Workflow condition failed %s: %s", node.id, e)
                result.node_status[node.id] = "skipped"
                return result

        try:
            ctx = {"outputs": result.outputs, "shared": shared, "input": shared.get("initial_input",""), "json": shared}
            ctx.update(shared)
            ctx["outputs"] = result.outputs
            if isinstance(shared.get("initial_input"), str):
                try:
                    ctx["json"] = json.loads(shared["initial_input"])
                except Exception:
                    ctx["json"] = shared.get("initial_input")
        except Exception:
            ctx = shared

        # ICM-X stage contract adaptation if opted-in on the node
        stage_adapter = None
        if getattr(node, "stage_manifest", None) is not None or getattr(node, "stage_id", None) is not None:
            try:
                from aios.icm.adapter import ICMStageAdapter

                stage_adapter = ICMStageAdapter(
                    node=node,
                    storage_root=shared.get("workspace_root") or "data",
                    org_id=shared.get("org_id") or "default",
                    run_id=shared.get("run_id") or conv_id,
                    db_session=shared.get("icm_db_session"),
                )
                stage_adapter.pre_execute(ctx, shared)
                # Approval/side-effect gate before any execution. Duplicate side
                # effects are skipped when a prior output exists.
                action = node.tool_name or node.agent_id or node.id
                side_key = stage_adapter.enforce_execution(shared, action=str(action))
                if side_key:
                    from aios.icm.contracts import manifest_fingerprint

                    attempts = result.outputs.get("_icm_stage_attempts") or {}
                    if isinstance(attempts, str):
                        try:
                            attempts = json.loads(attempts)
                        except Exception:
                            attempts = {}
                    prior = attempts.get(node.id) if isinstance(attempts, dict) else None
                    fp = manifest_fingerprint(stage_adapter.manifest)
                    if (
                        isinstance(prior, dict)
                        and prior.get("status") == "done"
                        and prior.get("manifest_fingerprint") == fp
                        and node.id in result.outputs
                    ):
                        result.node_status[node.id] = "done"
                        shared[node.output_key] = result.outputs[node.id]
                        shared[node.id] = result.outputs[node.id]
                        return result
            except Exception as e:
                logger.warning("ICM-X stage contract error for %s: %s", node.id, e)
                result.errors[node.id] = str(e)
                result.node_status[node.id] = "failed"
                raise

        if node.agent_id:
            from aios.db.engine import async_session
            from aios.db.models import Agent as AgentModel

            agent_model = None
            try:
                async with async_session() as sess:
                    agent_model = await sess.get(AgentModel, node.agent_id)
                    if agent_model:
                        try:
                            sess.expunge(agent_model)
                        except Exception:
                            pass  # detached test doubles / read-only sessions need no expunge
            except Exception as exc:
                raise ValueError(f"agent {node.agent_id} could not be loaded") from exc
            if not agent_model:
                raise ValueError(f"agent {node.agent_id} not found")
            if str(getattr(agent_model, "status", "") or "").lower() != "active":
                raise ValueError(f"agent {node.agent_id} is not active")
            org_id = str(shared.get("org_id") or shared.get("initial_input_org") or "").strip()
            agent_org_id = str(getattr(agent_model, "org_id", "") or "").strip()
            if org_id and agent_org_id != org_id:
                raise PermissionError(f"agent {node.agent_id} is outside organization {org_id}")
            # Use AutonomousAgent if agent is autonomous (100% autônomo)
            try:
                _gov = getattr(agent_model, "governance_config", None) or {}
                _is_auto = _gov.get("autonomous", True) or _gov.get("autonomy") == "autonomous"
            except Exception:
                _is_auto = True
            from aios.core.external_agent import ExternalHttpAgent, is_external_agent

            if is_external_agent(agent_model):
                runtime = ExternalHttpAgent(agent_model, attribution={"workflow_node_id": str(getattr(node, "id", "") or "")})
            elif _is_auto:
                from aios.core.autonomous_agent import AutonomousAgent
                runtime: AutonomousAgent | AgentRuntime = AutonomousAgent(agent_model, self._db_factory)
            else:
                runtime = AgentRuntime(agent_model, self._db_factory)
            msg = shared.get(node.output_key, shared.get("initial_input", ""))
            try:
                from aios.core.expressions import render_value as _rv
                msg = _rv(msg, ctx) if isinstance(msg, str) and "{{" in msg else msg
            except Exception:
                pass
            # Quiet opt-out: a node with nothing to report may answer with
            # the exact token; workflow_run_job strips it from outputs.
            from aios.core.routine_quiet import QUIET_INSTRUCTION

            msg = f"{msg}\n\n{QUIET_INSTRUCTION}"
            # Retry with reflection if configured
            _retries = getattr(node, "retry_count", 0) or 0
            output = None
            _trial = 0
            while True:
                try:
                    if stage_adapter is not None:
                        from aios.icm.enforcement import BudgetExceeded

                        _ok, _reason = stage_adapter.budget.can_call()
                        if not _ok:
                            raise BudgetExceeded(f"ICM stage budget: {_reason}")
                    output = await runtime.run(conv_id, str(msg))
                    break
                except Exception as _e:
                    decision = "abort"
                    if stage_adapter is not None:
                        from aios.icm.enforcement import classify_failure

                        decision = classify_failure(type(_e).__name__, stage_adapter.manifest.retry, _trial + 1)
                    elif _trial < _retries:
                        decision = "retry"
                    if decision == "retry":
                        # Generate reflection
                        try:
                            from aios.core.providers import get_provider
                            if stage_adapter is not None:
                                from aios.core.tracing import estimate_cost

                                stage_adapter.charge_llm(estimate_cost("openai/gpt-4o-mini", 256))
                            _llm = get_provider(agent_model.llm_config.get("model", "openai/gpt-4o-mini") if hasattr(agent_model, "llm_config") else "openai/gpt-4o-mini")
                            _refl = await _llm.chat_retry(messages=[{"role": "user", "content": f"Workflow node {node.id} failed: {_e}. Gere reflexão curta (1 frase) do que tentar diferente."}], model="openai/gpt-4o-mini", temperature=0.7, max_tokens=100)
                            _msg_ref = _refl.get("content", "")[:200]
                            msg = f"[Reflexão tentativa {_trial+1}: {_msg_ref}]\n" + str(msg)
                        except Exception:
                            pass
                        _trial += 1
                        continue
                    raise
            if stage_adapter is not None:
                try:
                    _rb = getattr(getattr(runtime, "runtime", runtime), "_icm_budget", None)
                    if _rb is not None:
                        stage_adapter.charge_llm(_rb.cost_usd)
                except Exception as e:
                    logger.warning("ICM stage cost attribution failed for %s: %s", node.id, e)
            if stage_adapter is not None:
                stage_adapter.validate_output(output)
            result.outputs[node.id] = output or ""
            result.node_status[node.id] = "done"
            try:
                shared[node.output_key] = output
                shared[node.id] = output
            except Exception:
                pass
        elif node.tool_name:
            from aios.core.tools import ToolEngine
            try:
                from aios.core.expressions import render_value as _rv2
                rendered_args = _rv2(dict(node.tool_args or {}), ctx)
                if isinstance(rendered_args, dict):
                    for k,v in list(rendered_args.items()):
                        if isinstance(v, str) and v.startswith("{") and v.endswith("}"):
                            try:
                                rendered_args[k] = json.loads(v)
                            except Exception:
                                pass
                else:
                    rendered_args = node.tool_args
            except Exception:
                rendered_args = node.tool_args
            if node.tool_name == "loop" and isinstance(rendered_args, dict):
                items = rendered_args.get("items") or rendered_args.get("input") or []
                if isinstance(items, str):
                    try:
                        items = json.loads(items)
                    except Exception:
                        items = []
                if not isinstance(items, list):
                    items = [items]
                if stage_adapter is not None:
                    stage_adapter.validate_output(json.dumps(items))
                result.outputs[node.id] = json.dumps(items)
                result.node_status[node.id] = "done"
                try:
                    shared[node.output_key] = json.dumps(items)
                    shared[node.id] = json.dumps(items)
                    shared[f"{node.id}_items"] = items
                except Exception:
                    pass
                if stage_adapter:
                    try:
                        provenance = stage_adapter.post_execute(output=json.dumps(items), shared=shared)
                        result.outputs[f"{node.id}_icm_provenance"] = json.dumps(provenance)
                        from aios.icm.checkpoint import record_stage_attempt

                        attempts = result.outputs.setdefault("_icm_stage_attempts", {})
                        record_stage_attempt(attempts, node.id, provenance, "done")
                    except Exception as e:
                        logger.warning("ICM-X stage post_execute warning for %s: %s", node.id, e)
                return result
            # `org` first: it is a local, and the ToolEngine line below read it
            # one statement early — UnboundLocalError on every tool node in
            # every workflow.
            org = shared.get("org_id") or shared.get("initial_input_org") or ""
            actor_ctx = shared.get("actor_context") if isinstance(shared.get("actor_context"), dict) else {}
            engine = ToolEngine(
                [node.tool_name],
                org_id=org or "",
                actor_user_id=str(actor_ctx.get("actor_user_id") or ""),
                actor_departments=set(actor_ctx.get("actor_departments") or []),
                is_founder=bool(actor_ctx.get("is_founder", False)),
                granted_record_ids=set(actor_ctx.get("granted_record_ids") or []),
            )
            args_json = json.dumps(rendered_args if isinstance(rendered_args, dict) else (node.tool_args or {}))
            approval_proof = None
            approval_bound = getattr(stage_adapter, "approval_bound", None) if stage_adapter is not None else None
            if approval_bound:
                from aios.core.action_policy import classify_tool_action

                gate = classify_tool_action(
                    node.tool_name,
                    rendered_args if isinstance(rendered_args, dict) else (node.tool_args or {}),
                    context={"org_id": org or ""},
                )
                if gate.requires_approval:
                    from aios.core.approval_evidence import verify_and_consume_approval
                    from aios.db.engine import async_session as _approval_session

                    trusted_tools = {
                        str(node.tool_name),
                        str(getattr(node, "id", "") or ""),
                        str(getattr(stage_adapter.manifest, "id", "") or ""),
                        *(str(t) for t in getattr(stage_adapter.manifest, "allowed_tools", ())),
                    } - {""}
                    async with _approval_session() as _adb:
                        evidence = await verify_and_consume_approval(
                            _adb,
                            org_id=org or "",
                            approval_action_id=approval_bound.get("approval_id"),
                            expected_tool_name=trusted_tools,
                            proof_args=rendered_args if isinstance(rendered_args, dict) else (node.tool_args or {}),
                            proof_tool_name=str(node.tool_name),
                        )
                        if evidence.ok:
                            await _adb.commit()
                    if not evidence.ok:
                        raise PermissionError(
                            f"ICM approval evidence invalid: {evidence.reason}"
                        )
                    approval_proof = evidence.proof
            sem = _get_org_semaphore(org or "global")
            _tool_trial = 0
            while True:
                try:
                    if stage_adapter is not None:
                        stage_adapter.budget.charge_tool()
                    async with sem:
                        output = await asyncio.wait_for(
                            engine.execute(
                                node.tool_name,
                                args_json,
                                approval_proof=approval_proof,
                            ),
                            timeout=node.timeout,
                        )
                    if stage_adapter is not None:
                        stage_adapter.validate_output(output)
                    result.outputs[node.id] = output or ""
                    result.node_status[node.id] = "done"
                    try:
                        parsed = json.loads(output) if isinstance(output, str) and output.strip().startswith("{") else output
                        if isinstance(parsed, dict) and "output" in parsed:
                            shared[node.output_key] = json.dumps(parsed["output"]) if isinstance(parsed["output"], (dict,list)) else str(parsed["output"])
                            shared[node.id] = shared[node.output_key]
                        elif isinstance(parsed, dict) and "branch" in parsed:
                            shared[node.output_key] = json.dumps(parsed)
                            shared[node.id] = json.dumps(parsed)
                        else:
                            shared[node.output_key] = output
                            shared[node.id] = output
                    except Exception:
                        shared[node.output_key] = output
                        shared[node.id] = output
                    break
                except Exception as e:
                    decision = "abort"
                    if stage_adapter is not None:
                        from aios.icm.enforcement import classify_failure

                        decision = classify_failure(type(e).__name__, stage_adapter.manifest.retry, _tool_trial + 1)
                    elif _tool_trial < (getattr(node, "retry_count", 0) or 0):
                        decision = "retry"
                    if decision == "retry":
                        try:
                            from aios.core.providers import get_provider
                            if stage_adapter is not None:
                                from aios.core.tracing import estimate_cost

                                stage_adapter.charge_llm(estimate_cost("openai/gpt-4o-mini", 256))
                            _llm2 = get_provider("openai/gpt-4o-mini")
                            _refl2 = await _llm2.chat_retry(messages=[{"role": "user", "content": f"Tool {node.tool_name} failed: {e}. Sugira ajuste nos args."}], model="openai/gpt-4o-mini", temperature=0.7, max_tokens=100)
                            logger.info("Workflow tool reflection for %s: %s", node.id, _refl2.get("content", "")[:200])
                        except Exception:
                            pass
                        _tool_trial += 1
                        continue
                    logger.exception("Workflow node execution failed: %s", node.id)
                    result.errors[node.id] = str(e)
                    result.node_status[node.id] = "failed"
                    raise

        if stage_adapter:
            try:
                out_val = result.outputs.get(node.id, "")
                provenance = stage_adapter.post_execute(output=out_val, shared=shared)
                result.outputs[f"{node.id}_icm_provenance"] = json.dumps(provenance)
                from aios.icm.checkpoint import record_stage_attempt, bind_approval

                attempts = result.outputs.setdefault("_icm_stage_attempts", {})
                attempt = record_stage_attempt(attempts, node.id, provenance, "done")
                approval_id = shared.get("approval_id")
                if approval_id:
                    attempts[node.id] = bind_approval(
                        attempt, approval_id, artifact_version=str(provenance.get("version") or "")
                    )
            except Exception as e:
                logger.warning("ICM-X stage post_execute warning for %s: %s", node.id, e)

        return result
