"""Hire tool: manager/agent-initiated team hiring behind human approval.

Direct calls (agent context, no approval marker) create a pending
PendingAction proposal with substrate-computed evidence and return pending.
Approved calls arrive via approval replay with `_hitl_approved_action`
marker; the ToolEngine has already verified the approval proof
(approval_evidence) before run(). Execution revalidates load/quota/max —
a stale approval aborts instead of hiring.
"""

import logging

from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


class HireTeamMemberInput(BaseModel):
    team_id: str = Field(description="ID da equipe contratante")
    role_template: str = Field(description="Papel/template a contratar (ex.: sdr)")
    justification: str = Field(default="", description="Justificativa da contratação (obrigatória sem aprovação)")
    locale: str = Field(default="pt", description="pt|en|es — idioma da justificativa/resumo")


class HireTeamMemberTool(BaseTool):
    name = "hire_team_member"
    description = (
        "Contrata um agente para uma equipe existente. HITL: sem aprovação "
        "humana, cria proposta pendente com evidências (carga, custo estimado, "
        "impacto estimado) para aprovação no painel/Slack."
    )
    input_model = HireTeamMemberInput

    async def run(self, team_id: str, role_template: str, justification: str = "",
                  locale: str = "pt", _hitl_approved_action: dict | None = None) -> dict:
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        agent_id = getattr(self, "_agent_id", "") or ""

        marker_ok = False
        action_id = ""
        decided_by = ""
        if isinstance(_hitl_approved_action, dict):
            action_id = str(_hitl_approved_action.get("action_id") or "")
            decided_by = str(_hitl_approved_action.get("decided_by") or "")
            marker_org = str(_hitl_approved_action.get("org_id") or "")
            if action_id and decided_by and marker_org == org_id:
                try:
                    from sqlalchemy import select

                    from aios.db.engine import async_session
                    from aios.db.models import PendingAction

                    async with async_session() as s:
                        row = (await s.execute(
                            select(PendingAction).where(
                                PendingAction.id == action_id,
                                PendingAction.org_id == org_id,
                                PendingAction.tool_name == "hire_team_member",
                            )
                        )).scalar_one_or_none()
                        # Replay consumes the row BEFORE execute, so status is
                        # already 'consumed' here; 'approved' covers direct
                        # approved-marker calls. Anything else is not a pass.
                        if row and (row.status or "") in ("approved", "consumed") \
                                and (row.decided_by or "") == decided_by:
                            marker_ok = True
                except Exception:
                    logger.warning("hire marker check failed", exc_info=True)

        if not marker_ok:
            if not (justification or "").strip():
                return {
                    "ok": False, "error": "justification required",
                    "detail": "Contratação exige justificativa com evidências; crie proposta pendente de aprovação.",
                }
            try:
                from aios.core.team_presets import create_hire_proposal

                proposal = await create_hire_proposal(
                    org_id, team_id, role_template,
                    justification=justification,
                    requested_by_agent_id=agent_id,
                    locale=locale or "pt",
                )
            except Exception as exc:
                logger.warning("hire proposal failed", exc_info=True)
                return {"ok": False, "error": str(exc)}
            return {
                "ok": True, "pending": True, "pending_id": proposal["id"],
                "deduped": proposal.get("deduped", False),
                "message": f"Proposta de contratação pendente de aprovação: {proposal['id']}",
                "evidence": proposal["evidence"],
            }

        # Approved path: stale-load recheck before hiring. Load normalized
        # since proposal -> abort (action already consumed; new proposal
        # needed if need returns). Quota/max revalidated inside substrate.
        outcome: dict = {}
        try:
            from aios.core.team_presets import hire_evidence, hire_team_member

            ev = await hire_evidence(org_id, team_id, role_template)
            overloaded_now = (ev.get("avg_response_ms") or 0) > 3000 or (ev.get("error_rate") or 0) > 0.05
            if ev["msgs_2h"] and not overloaded_now and not ev.get("cost_estimate_brl_month"):
                outcome = {"ok": False, "reason": "stale_load_normalized", "evidence": ev}
            else:
                result = await hire_team_member(
                    org_id, team_id, role_template,
                    requested_by=decided_by or agent_id,
                    justification=justification or "",
                    locale=locale or "pt",
                )
                outcome = {"ok": True, "hired": result, "evidence": ev}
        except ValueError as exc:
            outcome = {"ok": False, "reason": "blocked", "error": str(exc)}
        except Exception as exc:
            logger.exception("hire execution failed")
            outcome = {"ok": False, "reason": "error", "error": str(exc)}

        # Persist outcome on the consumed row + audit (best-effort).
        try:
            from sqlalchemy import select

            from aios.db.engine import async_session
            from aios.db.models import PendingAction

            async with async_session() as s:
                row = await s.get(PendingAction, action_id)
                if row:
                    ev2 = dict(row.evidence or {})
                    ev2["execution_outcome"] = {
                        k: outcome.get(k) for k in ("ok", "reason", "error", "hired")
                    }
                    row.evidence = ev2
                    await s.commit()
        except Exception:
            logger.debug("hire outcome persist failed", exc_info=True)
        return outcome


TOOL_REGISTRY["hire_team_member"] = {"code_reference": "aios.tools.hire.HireTeamMemberTool"}
