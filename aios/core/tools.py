"""Tool execution engine. Allow-list based — no arbitrary imports."""

import asyncio
import importlib
import json
import logging
from typing import Any

from aios.tools.registry import TOOL_REGISTRY
from aios.core.action_policy import classify_tool_action
from aios.core.approval_evidence import ApprovalProof, approval_proof_matches

logger = logging.getLogger(__name__)

# Built-in tool modules that are safe to import
_ALLOWED_MODULES = {
    "aios.tools.calculator",
    "aios.tools.web_search",
    "aios.tools.send_email",
    "aios.tools.send_whatsapp",
    "aios.tools.read_file",
    "aios.tools.current_datetime",
    "aios.tools.http_get",
    "aios.tools.http_request",
    "aios.tools.code",
    "aios.tools.transform",
    "aios.tools.if_branch",
    "aios.tools.wait",
    "aios.tools.hubspot",
    "aios.tools.pipedrive",
    "aios.tools.rdstation",
    "aios.tools.transcribe",
    "aios.tools.dynamic",
    "aios.tools.crm",
    "aios.tools.lead_scoring",
    "aios.tools.leads",
    "aios.tools.sql_query",
    "aios.tools.python_sandbox",
    "aios.tools.rag_search",
    "aios.tools.etl_url",
    "aios.tools.calendar",
    "aios.tools.meet",
    "aios.tools.schedule_tasks",
    "aios.tools.schedule_requests",
    "aios.tools.hire",
    "aios.tools.load_skills",
    "aios.tools.read_skill",
    "aios.tools.memory",
    "aios.tools.cal_booking",
    "aios.tools.proactive_alerts",
    "aios.tools.team_collaboration",
    "aios.tools.voice_call",
    "aios.tools.whatsapp_template",
    "aios.tools.whatsapp_template_studio",
    "aios.tools.mcp_external",
    "aios.tools.br_enrich",
    "aios.tools.gmail",
    "aios.tools.whatsapp_pending",
}

# Safety limits
_TOOL_TIMEOUT = 30.0  # seconds per tool call
_TOOL_MAX_RETRIES = 2
# Tools that change the world outside AIOS. Retrying these after an ambiguous
# failure duplicates the effect: the call may have succeeded and only the
# response was lost. `send_email` sent three emails, `crm_create_deal` created
# three deals. Everything else here is a read or a pure computation, so a retry
# is free and correct.
_TOOL_NON_IDEMPOTENT = {
    "send_email",
    "send_whatsapp",
    "notify_human",
    "ask_team_manager",
    "crm_create_deal",
    "crm_delete_deal",
    "crm_merge_deals",
    "crm_set_follow_up",
    "whatsapp_template",
    "calendar_create_event",
    "cal_booking",
    "meet_create_link",
    "personal_task_create",
    "request_owner_time",
    "voice_call",
    "draft_email_reply",  # retry would create a second draft in Gmail
}
_TOOL_MAX_OUTPUT = 100_000  # chars
_TOOL_MAX_INPUT_ARGS = 50_000  # chars
_TOOL_CALL_TRACKING: dict[str, int] = {}  # tool_name -> count for audit

# ponytail: in-memory tool audit. DB-backed when observability scales.


class ToolExecutionError(Exception):
    pass


class ToolEngine:
    def __init__(
        self,
        tool_names: list[str],
        org_id: str = "",
        agent_id: str = "",
        *,
        actor_user_id: str = "",
        actor_departments: set[str] | None = None,
        is_founder: bool = False,
        granted_record_ids: set[str] | None = None,
        actor_resolver=None,
    ):
        self.tools: dict[str, Any] = {}
        self.org_id = org_id or ""
        # Caller identity for tools that answer "who is asking" (team_collaboration
        # resolves the caller's team from it). Empty on admin/dashboard paths,
        # where there is no agent — those callers pass org only.
        self.agent_id = agent_id or ""
        self.actor_user_id = actor_user_id or ""
        self.actor_departments = set(actor_departments or [])
        self.is_founder = bool(is_founder)
        self.granted_record_ids = set(granted_record_ids or [])
        # Optional async/sync callback returning dict with actor keys.
        # Used lazily before execution when injected context is absent.
        self.actor_resolver = actor_resolver
        self._actor_resolved = False
        self.missing: list[str] = []
        for name in tool_names:
            # A tool name that no longer exists must not take the whole agent
            # down: ToolEngine is built in AgentRuntime.__init__, so raising
            # here meant one stale name made the agent unrunnable. Skip and
            # record it; the agent keeps the tools it can actually use.
            try:
                self.tools[name] = self._load(name)
            except Exception as e:
                self.missing.append(name)
                # ERROR, not warning: a tool the customer configured that cannot
                # load is a broken agent, and the LLM is never told — it just
                # cannot do the thing its prompt promises. `missing` is read
                # nowhere else, so the log line is the only signal.
                logger.error(
                    "Tool '%s' unavailable for agent %s — it will NOT be offered "
                    "to the model: %s",
                    name, agent_id or "?", e,
                )

    def schemas(self) -> list[dict]:
        return [tool.openai_schema() for tool in self.tools.values()]

    def set_actor_context(
        self,
        *,
        actor_user_id: str | None = None,
        actor_departments: set[str] | None = None,
        is_founder: bool | None = None,
        granted_record_ids: set[str] | None = None,
        resolved: bool = True,
    ) -> None:
        """Inject best-effort actor/grant context after construction.

        Knowledge tools fail closed when unresolved; callers may set context from
        request, agent extra_data hints, or resolved user identity.
        """
        if actor_user_id is not None:
            self.actor_user_id = actor_user_id or ""
        if actor_departments is not None:
            self.actor_departments = set(actor_departments or [])
        if is_founder is not None:
            self.is_founder = bool(is_founder)
        if granted_record_ids is not None:
            self.granted_record_ids = set(granted_record_ids or [])
        self._actor_resolved = bool(resolved)

    def _has_actor_context(self) -> bool:
        return bool(
            self.actor_user_id
            or self.actor_departments
            or self.is_founder
            or self.granted_record_ids
        )

    async def _ensure_actor_context(self) -> None:
        if self._actor_resolved or self._has_actor_context() or not self.actor_resolver:
            self._actor_resolved = self._actor_resolved or self._has_actor_context()
            return
        try:
            resolved = self.actor_resolver()
            if asyncio.iscoroutine(resolved):
                resolved = await resolved
            if isinstance(resolved, dict):
                self.set_actor_context(
                    actor_user_id=resolved.get("actor_user_id", self.actor_user_id),
                    actor_departments=set(resolved.get("actor_departments") or []),
                    is_founder=bool(resolved.get("is_founder", self.is_founder)),
                    granted_record_ids=set(resolved.get("granted_record_ids") or []),
                    resolved=True,
                )
            else:
                self._actor_resolved = True
        except Exception:
            logger.debug("actor_resolver failed; keeping fail-closed actor context", exc_info=True)
            self._actor_resolved = True

    async def execute(
        self,
        name: str,
        args_json: str,
        *,
        approval_proof: ApprovalProof | None = None,
        mission_id: str | None = None,
        autonomy_level: int = 1,
        financial_limit_brl: float = 0.0,
        decision_level: int | None = None,
        hitl_value_threshold: float | None = None,
        db=None,
    ) -> str:
        if db is not None and self.org_id:
            from aios.core.limits import check_org_limits
            allowed, reason = await check_org_limits(
                self.org_id, db, agent_id=self.agent_id or None
            )
            if not allowed:
                raise ToolExecutionError(reason)
        from aios.core.action_policy import is_denied, load_org_deny_tools
        if is_denied(name):
            raise ToolExecutionError(f"Tool '{name}' blocked by guardrail policy (deny)")
        if self.org_id and name in await load_org_deny_tools(self.org_id):
            raise ToolExecutionError(f"Tool '{name}' blocked by org deny policy (deny)")
        tool = self.tools.get(name)
        if not tool:
            raise ToolExecutionError(f"Unknown tool: {name}")

        # double-check tool is in registry allow-list
        entry = TOOL_REGISTRY.get(name)
        if not entry:
            raise ToolExecutionError(f"Tool '{name}' not in registry")
        try:
            from sqlalchemy import select as _select

            from aios.db.engine import async_session
            from aios.db.models import Tool as _Tool

            tool_query = _select(_Tool).where(_Tool.name == name)
            if self.org_id:
                tool_query = tool_query.where(_Tool.org_id == self.org_id)
            async with async_session() as sess:
                db_tool = (await sess.execute(tool_query)).scalars().first()
        except Exception as exc:
            raise ToolExecutionError(f"Tool '{name}' status check failed") from exc
        if db_tool is not None and db_tool.status != "active":
            raise ToolExecutionError(
                f"Tool '{name}' is not active (status={db_tool.status})"
            )
        mod_path = entry["code_reference"]
        module_name = mod_path.rsplit(".", 1)[0]
        if module_name not in _ALLOWED_MODULES:
            raise ToolExecutionError(f"Tool '{name}' module not allowed")

        # input size limit
        if len(args_json) > _TOOL_MAX_INPUT_ARGS:
            raise ToolExecutionError(
                f"Tool args too large ({len(args_json)} chars, max {_TOOL_MAX_INPUT_ARGS})"
            )

        try:
            args = json.loads(args_json)
        except json.JSONDecodeError:
            raise ToolExecutionError("Invalid JSON args")

        # Central action policy — defense-in-depth, fail-closed for unknown/risky side effects.
        _ctx: dict = {"org_id": self.org_id, "agent_id": self.agent_id}
        if hitl_value_threshold is not None:
            _ctx["hitl_value_threshold"] = hitl_value_threshold
        decision = classify_tool_action(name, args, context=_ctx)
        if decision.requires_approval:
            from aios.governance.autonomy import evaluate_autonomy, risk_for_action_class

            # Cap check: deal value is the impact; spent is cumulative
            # month-to-date for CRM tools (durable ledger = CrmDealVersion
            # value/create rows by this agent — no new table). Other tools
            # keep spent=0: their impact is not denominated in deal value.
            _impact = 0.0
            _spent = 0.0
            if name in ("crm_create_deal", "crm_update_deal") and isinstance(args, dict):
                for _k in ("value", "amount", "valor"):
                    _v = args.get(_k)
                    if isinstance(_v, (int, float)) and not isinstance(_v, bool):
                        _impact = float(_v)
                        break
                if db is not None and self.agent_id and self.org_id:
                    try:
                        from datetime import datetime, timezone

                        from sqlalchemy import select as _sel

                        from aios.db.models import CrmDealVersion

                        _month_start = datetime.now(timezone.utc).replace(
                            day=1, hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
                        _vals = (await db.execute(_sel(CrmDealVersion.new_value).where(
                            CrmDealVersion.org_id == self.org_id,
                            CrmDealVersion.changed_by == self.agent_id,
                            CrmDealVersion.field.in_(("value", "create")),
                            CrmDealVersion.created_at >= _month_start,
                        ))).scalars().all()
                        for _nv in _vals:
                            try:
                                _spent += float(str(_nv).rsplit("|", 1)[-1])
                            except (TypeError, ValueError):
                                continue
                    except Exception:
                        logger.warning("autonomy spent lookup failed tool=%s", name, exc_info=True)
                        _spent = 0.0

            verdict = evaluate_autonomy(
                level=autonomy_level,
                risk=risk_for_action_class(decision.action_class.value),
                action_class=decision.action_class.value,
                budget_impact_brl=_impact,
                spent_brl=_spent,
                financial_limit_brl=financial_limit_brl,
                decision_level=decision_level,
            )
            if approval_proof is None and verdict["decision"] == "allow":
                # Deterministic autonomy policy permits autonomous execution here.
                pass
            elif approval_proof is None:
                logger.warning(
                    "Action policy blocked tool=%s class=%s org=%s agent=%s reason=%s autonomy=%s",
                    name, decision.action_class.value, self.org_id, self.agent_id,
                    decision.reason, verdict["reason"],
                )
                raise ToolExecutionError(
                    f"HITL/action policy: {decision.reason or 'approval required'} (autonomy: {verdict['reason']})"
                )
            elif not approval_proof_matches(
                approval_proof, org_id=self.org_id, tool_name=name, args=args, mission_id=mission_id or None
            ):
                logger.warning(
                    "Action policy blocked tool=%s class=%s org=%s agent=%s reason=%s proof=%s",
                    name, decision.action_class.value, self.org_id, self.agent_id,
                    decision.reason, "invalid" if approval_proof is not None else "missing",
                )
                raise ToolExecutionError(
                    f"HITL/action policy: {decision.reason or 'approval required'}"
                )

        # audit tracking
        _TOOL_CALL_TRACKING[name] = _TOOL_CALL_TRACKING.get(name, 0) + 1

        last_err = None
        await self._ensure_actor_context()
        # Org/actor context for tools. Knowledge tools must fail closed when
        # actor context is absent; callers may inject explicit actor attrs.
        try:
            tool._org_id = self.org_id
            tool._agent_id = self.agent_id
            tool._actor_user_id = self.actor_user_id
            tool._actor_departments = set(self.actor_departments)
            tool._is_founder = bool(self.is_founder)
            tool._granted_record_ids = set(self.granted_record_ids)
            tool._actor_resolved = bool(self._actor_resolved or self._has_actor_context())
        except Exception:
            pass
        # A retry is only safe for tools whose effect is idempotent. Retrying
        # `send_email` after a lost response sent the email three times.
        max_attempts = 1 if name in _TOOL_NON_IDEMPOTENT else _TOOL_MAX_RETRIES + 1
        for attempt in range(max_attempts):
            try:
                result = await asyncio.wait_for(
                    tool.run(**args),
                    timeout=_TOOL_TIMEOUT,
                )
                output = json.dumps(result) if isinstance(result, dict) else str(result)
                # output size limit
                if len(output) > _TOOL_MAX_OUTPUT:
                    output = output[:_TOOL_MAX_OUTPUT] + "\n... [truncated]"
                return output
            except TimeoutError:
                last_err = f"Tool '{name}' timed out after {_TOOL_TIMEOUT}s"
                if attempt < max_attempts - 1:
                    await asyncio.sleep(0.5)
                else:
                    raise ToolExecutionError(last_err)
            except Exception as e:
                logger.exception("Tool %s attempt %d failed", name, attempt + 1)
                last_err = str(e)
                # A permission denial is a verdict, not a hiccup. Retrying it
                # three times bought three identical tracebacks and the same
                # answer. TypeError/ValueError/KeyError/AttributeError join it:
                # they are argument-shape faults the model will not fix on a
                # second identical call, and each retry burned up to another
                # 30s of the agent's wall clock on a guaranteed failure.
                deterministic = isinstance(
                    e,
                    (
                        PermissionError,
                        ToolExecutionError,
                        TypeError,
                        ValueError,
                        KeyError,
                        AttributeError,
                    ),
                )
                if attempt < max_attempts - 1 and not deterministic:
                    await asyncio.sleep(0.5)
                else:
                    raise ToolExecutionError(f"Tool '{name}' failed: {last_err}")

        raise ToolExecutionError(f"Tool '{name}' failed: {last_err}")

    @staticmethod
    def audit_summary() -> dict:
        return dict(_TOOL_CALL_TRACKING)

    def _load(self, name: str) -> Any:
        entry = TOOL_REGISTRY.get(name)
        if not entry:
            raise ValueError(f"Tool '{name}' not registered")
        if entry.get("dynamic") and entry.get("instance"):
            return entry["instance"]
        mod_path = entry["code_reference"]
        module_name = mod_path.rsplit(".", 1)[0]
        if module_name not in _ALLOWED_MODULES:
            raise ValueError(f"Tool module '{module_name}' not in allow-list")
        mod = importlib.import_module(module_name)
        cls_name = mod_path.rsplit(".", 1)[1]
        cls = getattr(mod, cls_name)
        return cls()

    @staticmethod
    def register_runtime_tool(
        name: str, description: str, code: str, input_schema: dict | None = None
    ):
        from aios.tools.dynamic import register_dynamic_tool

        return register_dynamic_tool(name, description, code, input_schema)

    @staticmethod
    def load_db_tools(db_tools: list):
        for t in db_tools:
            if t.name in TOOL_REGISTRY:
                continue
            if t.code_reference and t.code_reference.startswith("code:"):
                code = t.code_reference[5:]
                from aios.tools.dynamic import register_dynamic_tool

                register_dynamic_tool(t.name, t.description, code, t.input_schema)
            else:
                TOOL_REGISTRY[t.name] = {
                    "code_reference": t.code_reference
                    or f"aios.tools.dynamic.{t.name}",
                    "description": t.description,
                    "input_schema": t.input_schema,
                }
