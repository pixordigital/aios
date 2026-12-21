import logging
import os
from datetime import datetime, timedelta, timezone

import httpx
from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


def _now_utc() -> datetime:
    """Naive UTC — crm_deals columns are TIMESTAMP WITHOUT TIME ZONE."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _agent_id(tool) -> str | None:
    return getattr(tool, "_agent_id", "") or None


async def _record_external_id(org_id: str, deal_id: str, key: str, ext_id: str, changed_by) -> None:
    if not ext_id:
        return
    try:
        from aios.core import crm_service
        from aios.db.engine import async_session

        async with async_session() as s:
            await crm_service.update_deal(s, org_id, deal_id, extra_data={key: ext_id},
                                          changed_by=changed_by, changed_by_type="agent")
            await s.commit()
    except Exception:
        logger.warning("record external id %s failed deal=%s", key, deal_id, exc_info=True)


class CRMCreateDealInput(BaseModel):
    lead_email: str = Field(description="Email do lead")
    lead_name: str = Field(description="Nome do lead")
    company: str = Field(default="", description="Empresa")
    deal_stage: str = Field(
        default="mql", description="mql|sql|opportunity|closed_won|closed_lost"
    )
    value: float = Field(default=0, description="Valor estimado")
    notes: str = Field(default="", description="Notas do SDR")
    score: int = Field(default=0, description="lead_score 0-100 para auto stage")
    pipeline: str = Field(default="default", description="pipeline/unidade")


class CRMTool(BaseTool):
    name = "crm_create_deal"
    input_model = CRMCreateDealInput
    description = "Cria deal no CRM interno 100% IA + HubSpot/webhook se configurado. Auto-cria no kanban."

    async def run(
        self,
        lead_email: str,
        lead_name: str,
        company: str = "",
        deal_stage: str = "mql",
        value: float = 0,
        notes: str = "",
        score: int = 0,
        pipeline: str = "default",
    ) -> dict:
        if not lead_email or "@" not in lead_email:
            return {"ok": False, "error": "lead_email inválido"}
        if not lead_name or len(lead_name.strip()) < 2:
            return {"ok": False, "error": "lead_name obrigatório (≥2 chars)"}
        if value and float(value) < 0:
            return {"ok": False, "error": "value não pode ser negativo"}
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}

        # C3: score → stage automático
        try:
            sc = int(score or 0)
            if sc >= 85:
                deal_stage = "sql"
            elif sc >= 70:
                deal_stage = "mql"
            elif sc > 0 and sc < 20:
                deal_stage = "prospection"
        except Exception:
            pass

        payload = {
            "lead_email": lead_email, "lead_name": lead_name, "company": company,
            "deal_stage": deal_stage, "value": value, "notes": notes[:1000],
            "source": "aios_sdr",
        }
        agent_id = _agent_id(self)
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session

            async with async_session() as s:
                deal, created = await crm_service.create_deal(
                    s, org_id, lead_name=lead_name, lead_email=lead_email,
                    stage=deal_stage, value=float(value or 0), source="whatsapp",
                    score=int(score or 0), pipeline=pipeline or "default",
                    agent_id=agent_id, notes=notes, company=company,
                    changed_by=agent_id)
                await s.commit()
                internal_id = deal.id
                if not created:
                    return {"ok": True, "provider": "internal-dedup", "deal_id": internal_id,
                            "internal_id": internal_id, "payload": payload, "dedup": True}
        except Exception as e:
            logger.warning("Internal CRM create failed %s", e)
            return {"ok": False, "error": "deal não criado no CRM interno", "payload": payload}

        # External syncs are best-effort mirrors of the internal deal,
        # never the system of record and never an early return.
        pipedrive_key = os.getenv("PIPEDRIVE_API_KEY") or os.getenv("AIOS_PIPEDRIVE_API_KEY", "")
        if pipedrive_key:
            try:
                domain = os.getenv("PIPEDRIVE_DOMAIN") or os.getenv("AIOS_PIPEDRIVE_DOMAIN", "api")
                async with httpx.AsyncClient(timeout=15) as c:
                    r = await c.post(
                        f"https://{domain}.pipedrive.com/api/v1/deals?api_token={pipedrive_key}",
                        json={"title": f"{lead_name} - {company}", "value": value, "currency": "BRL", "status": "open", "visible_to": 3})
                    if r.status_code < 300:
                        ext = str((r.json().get("data") or {}).get("id") or "")
                        await _record_external_id(org_id, internal_id, "pipedrive_deal_id", ext, agent_id)
                    else:
                        logger.warning("Pipedrive create failed %s %s", r.status_code, r.text[:500])
            except Exception as e:
                logger.warning("Pipedrive mirror failed %s", e)

        zendesk_sub = os.getenv("ZENDESK_SUBDOMAIN") or os.getenv("AIOS_ZENDESK_SUBDOMAIN", "")
        zendesk_email = os.getenv("ZENDESK_EMAIL") or os.getenv("AIOS_ZENDESK_EMAIL", "")
        zendesk_key = os.getenv("ZENDESK_API_KEY") or os.getenv("AIOS_ZENDESK_API_KEY", "")
        if zendesk_sub and zendesk_key and zendesk_email:
            try:
                async with httpx.AsyncClient(timeout=15) as c:
                    r = await c.post(
                        f"https://{zendesk_sub}.zendesk.com/api/v2/tickets",
                        json={"ticket": {"subject": f"Lead {lead_name} - {company}", "comment": {"body": notes[:1000]}, "requester": {"name": lead_name, "email": lead_email}, "priority": "normal"}},
                        auth=(f"{zendesk_email}/token", zendesk_key))
                    if r.status_code >= 300:
                        logger.warning("Zendesk create failed %s %s", r.status_code, r.text[:500])
            except Exception as e:
                logger.warning("Zendesk mirror failed %s", e)

        astrea_hook = os.getenv("ASTREA_WEBHOOK_URL") or os.getenv("AIOS_ASTRA_WEBHOOK_URL", "") or os.getenv("AIOS_ASTREA_WEBHOOK_URL", "")
        if astrea_hook:
            try:
                async with httpx.AsyncClient(timeout=15) as c:
                    await c.post(astrea_hook, json={"nome": lead_name, "email": lead_email, "empresa": company, "valor": value, "observacoes": notes[:1000], "origem": "AIOS"})
            except Exception as e:
                logger.warning("Astrea mirror failed %s", e)

        hs_key = os.getenv("HUBSPOT_API_KEY", "") or os.getenv("AIOS_HUBSPOT_API_KEY", "")
        if hs_key:
            try:
                async with httpx.AsyncClient(timeout=15) as c:
                    r = await c.post(
                        "https://api.hubapi.com/crm/v3/objects/deals",
                        headers={"Authorization": f"Bearer {hs_key}"},
                        json={"properties": {"dealname": f"{lead_name} - {company}", "dealstage": deal_stage, "amount": str(value), "hubspot_owner_id": ""}})
                    if r.status_code < 300:
                        await _record_external_id(org_id, internal_id, "hubspot_deal_id", str(r.json().get("id") or ""), agent_id)
                    else:
                        logger.warning("HubSpot create failed %s %s", r.status_code, r.text[:500])
            except Exception as e:
                logger.warning("HubSpot mirror failed %s", e)

        webhook = os.getenv("AIOS_CRM_WEBHOOK_URL", "")
        if not webhook:
            try:
                from aios.config import settings

                webhook = getattr(settings, "crm_webhook_url", "") or ""
            except Exception:
                webhook = ""
        if webhook:
            try:
                async with httpx.AsyncClient(timeout=10) as c:
                    await c.post(webhook, json=payload)
            except Exception as e:
                logger.warning("webhook mirror failed %s", e)

        return {"ok": True, "provider": "internal", "deal_id": internal_id,
                "internal_id": internal_id, "payload": payload}


class CRMUpdateDealInput(BaseModel):
    deal_id: str = Field(description="ID do deal")
    stage: str = Field(default="", description="Nova etapa (vazio = não muda)")
    notes: str = Field(default="", description="Notas do agente")
    value: float | None = Field(default=None, description="Novo valor em BRL")
    score: int | None = Field(default=None, description="Novo score 0-100")
    lead_name: str = Field(default="", description="Corrigir nome do lead")
    lead_email: str = Field(default="", description="Corrigir email do lead")
    lead_phone: str = Field(default="", description="Corrigir telefone do lead")
    agent_id: str = Field(default="", description="Reatribuir dono (agent_id)")
    team_id: str = Field(default="", description="Reatribuir time (team_id)")
    discount: float | None = Field(default=None, description="Desconto % aplicado (fica em auditoria, não bloqueia)")
    llm_confidence: int | None = Field(default=None, description="Confiança da verificação 0-10 (anotação; nunca campo de contato)")


async def _gate_prospect_contacts(s, org_id: str, deal_id: str, lead_email: str, lead_phone: str):
    """Prospecção deals (source=lead_finder) only accept contact writes that
    match validated base contatos of the deal's cnpj_raiz — the same rule the
    seed uses (Receita cadastral email, or site email of a verified site;
    phone/whatsapp with validated=True). LLM proposals that fail the gate are
    dropped so br_enrich stays the only contact publisher. Returns
    (email, phone, ignored_fields). Non-prospect deals pass through."""
    from sqlalchemy import select as _sel

    from aios.db.models import CrmDeal
    from aios.tools.leads import LEAD_SOURCE

    deal = (await s.execute(_sel(CrmDeal).where(
        CrmDeal.id == deal_id, CrmDeal.org_id == org_id))).scalars().first()
    if deal is None or (deal.source or "") != LEAD_SOURCE:
        return lead_email, lead_phone, []
    ignored: list[str] = []
    raiz = str((deal.extra_data or {}).get("cnpj_raiz") or "")
    if not raiz:
        if lead_email:
            ignored.append("lead_email")
        if lead_phone:
            ignored.append("lead_phone")
        return None, None, ignored
    from aios.core.br_empresas import BrContato

    cts = (await s.execute(_sel(BrContato).where(
        BrContato.cnpj_raiz == raiz, BrContato.status == "active"))).scalars().all()
    site_ok = any(getattr(c, "validated", None) is True for c in cts)
    email, phone = lead_email, lead_phone
    if lead_email:
        import re as _re

        ok = any(
            c.tipo == "email"
            and (c.valor or "").strip().lower() == lead_email.strip().lower()
            and ((c.source or "") == "receita" or ((c.source or "") == "site" and site_ok))
            for c in cts)
        if not ok:
            ignored.append("lead_email")
            email = None
    if lead_phone:
        import re as _re

        def _num(v: str) -> str:
            d = _re.sub(r"\D", "", v or "")
            return d[2:] if d.startswith("55") and len(d) > 11 else d

        dg = _num(lead_phone)
        ok = any(
            c.tipo in ("phone", "whatsapp") and getattr(c, "validated", None) is True
            and _num(c.valor or "") == dg
            for c in cts)
        if not ok:
            ignored.append("lead_phone")
            phone = None
    return email, phone, ignored


class CRMUpdateTool(BaseTool):
    name = "crm_update_deal"
    description = ("Atualiza deal no CRM: etapa, valor, score, dados do lead e dono. "
                   "Em leads de prospecção, email/telefone só entram se já estiverem "
                   "validados na base (use br_enrich para descobrir/validar contatos novos). "
                   "Entre etapas abertas o agente move livremente; fechamento e "
                   "valor acima do teto passam por aprovação do runtime.")
    input_model = CRMUpdateDealInput

    async def run(self, deal_id: str, stage: str = "", notes: str = "",
                  value: float | None = None, score: int | None = None,
                  lead_name: str = "", lead_email: str = "",
                  lead_phone: str = "", agent_id: str = "",
                  team_id: str = "", discount: float | None = None,
                  llm_confidence: int | None = None,
                  _hitl_approved_action: dict | None = None) -> dict:
        # HITL lives in the runtime gate + engine proof; this tool never
        # creates its own PendingAction. `_hitl_approved_action` is accepted
        # only because orphan replay injects it into args.
        _ = _hitl_approved_action
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        me = _agent_id(self)
        ignored_fields: list[str] = []
        extra: dict | None = None
        if llm_confidence is not None:
            extra = {"llm_confidence": max(0, min(10, int(llm_confidence)))}
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session

            async with async_session() as s:
                if lead_email or lead_phone:
                    lead_email, lead_phone, ignored_fields = await _gate_prospect_contacts(
                        s, org_id, deal_id, lead_email, lead_phone)
                deal, changed = await crm_service.update_deal(
                    s, org_id, deal_id, stage=stage or None, value=value, score=score,
                    lead_name=lead_name or None, lead_email=lead_email or None,
                    lead_phone=lead_phone or None, agent_id=agent_id or None,
                    team_id=team_id or None, notes=notes or None, discount_pct=discount,
                    extra_data=extra,
                    changed_by=me, changed_by_type="agent", actor_id=me or "")
                await s.commit()
                result = {"ok": True, "provider": "internal", "deal_id": deal.id,
                          "stage": deal.stage, "value": deal.value,
                          "updated_fields": changed,
                          "message": "nada a alterar" if not changed else "ok"}
                if ignored_fields:
                    result["ignored_fields"] = ignored_fields
        except LookupError:
            return {"ok": False, "error": "deal não encontrado"}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            logger.warning("Internal CRM update failed %s", e)
            return {"ok": False, "error": str(e)}

        webhook = os.getenv("AIOS_CRM_WEBHOOK_URL", "")
        if webhook:
            try:
                async with httpx.AsyncClient(timeout=10) as c:
                    await c.post(webhook, json={"deal_id": deal_id, "stage": stage,
                                                "notes": notes, "action": "update"})
            except Exception as e:
                logger.warning("webhook mirror failed %s", e)
        return result


class CRMMergeDealsInput(BaseModel):
    lead_email: str = Field(description="Email do lead para buscar duplicados")
    keep_strategy: str = Field(default="oldest", description="oldest|highest_value|newest - qual deal manter")


class CRMMergeTool(BaseTool):
    name = "crm_merge_deals"
    input_model = CRMMergeDealsInput
    description = "Mescla deals duplicados do mesmo lead_email na mesma org. Mantém 1 deal e deleta os outros."

    async def run(self, lead_email: str, keep_strategy: str = "oldest") -> dict:
        if not lead_email or "@" not in lead_email:
            return {"ok": False, "error": "lead_email inválido"}
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session

            async with async_session() as s:
                result = await crm_service.merge_deals(
                    s, org_id, lead_email, keep_strategy=keep_strategy,
                    changed_by=_agent_id(self))
                await s.commit()
                return result
        except Exception as e:
            logger.warning("CRM merge failed %s", e)
            return {"ok": False, "error": str(e)}


OPEN_STAGES = ("prospection", "mql", "sql", "opportunity")
CLOSED_STAGES = ("closed_won", "closed_lost")


class CRMListDealsInput(BaseModel):
    stage: str = Field(default="", description="Filtra por stage (vazio = todos abertos)")
    limit: int = Field(default=25, ge=1, le=100)


class CRMListDealsTool(BaseTool):
    name = "crm_list_deals"
    description = "Lista deals do CRM com stage, valor, próximo follow-up e dias sem contato."
    input_model = CRMListDealsInput

    async def run(self, stage: str = "", limit: int = 25) -> dict:
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session
            from aios.db.models import CrmDeal
            from sqlalchemy import select as _sel

            async with async_session() as s:
                q = _sel(CrmDeal).where(CrmDeal.org_id == org_id)
                stage = (stage or "").strip()
                if stage:
                    canon = crm_service.normalize_stage(stage)
                    stages = [canon] if canon else [stage]
                    if canon:
                        stages += [a for a, c in crm_service.STAGE_ALIASES.items() if c == canon]
                    q = q.where(CrmDeal.stage.in_(stages))
                else:
                    q = q.where(CrmDeal.stage.notin_(CLOSED_STAGES))
                deals = (await s.execute(q.order_by(CrmDeal.updated_at.desc()).limit(max(1, min(100, limit))))).scalars().all()
                now = crm_service._parse_dt(_now_utc())
                out = []
                for d in deals:
                    last_dt = crm_service._parse_dt((d.extra_data or {}).get("last_contacted_at"))
                    out.append({
                        "deal_id": d.id, "lead_name": d.lead_name,
                        "lead_email": d.lead_email, "stage": d.stage, "value": d.value,
                        "score": d.score,
                        "next_follow_up": (d.extra_data or {}).get("next_follow_up", ""),
                        "days_since_contact": (now - last_dt).days if last_dt else None,
                        "notes": ((d.extra_data or {}).get("last_ai_notes") or "")[:300],
                    })
                return {"ok": True, "count": len(out), "deals": out}
        except Exception as e:
            logger.warning("CRM list deals failed: %s", e)
            return {"ok": False, "error": str(e)}


class CRMSetFollowUpInput(BaseModel):
    deal_id: str = Field(description="ID do deal")
    days_from_now: int = Field(description="Dias até o follow-up (0 = hoje)")
    note: str = Field(default="", description="Lembrete do que fazer")


class CRMSetFollowUpTool(BaseTool):
    name = "crm_set_follow_up"
    description = "Agenda follow-up num deal (vira lembrete consultável em crm_stale_deals)."
    input_model = CRMSetFollowUpInput

    async def run(self, deal_id: str, days_from_now: int = 1, note: str = "") -> dict:
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session

            when = _now_utc() + timedelta(days=int(days_from_now or 0))
            async with async_session() as s:
                await crm_service.set_follow_up(s, org_id, deal_id, when.isoformat(),
                                                 note=note, changed_by=_agent_id(self))
                await s.commit()
                return {"ok": True, "deal_id": deal_id, "next_follow_up": when.isoformat(), "note": note}
        except LookupError:
            return {"ok": False, "error": "deal não encontrado"}
        except Exception as e:
            logger.warning("CRM set follow-up failed: %s", e)
            return {"ok": False, "error": str(e)}


class CRMStaleDealsInput(BaseModel):
    stale_days: int = Field(default=7, ge=1, le=180, description="Dias sem contato para considerar parado")
    include_overdue: bool = Field(default=True, description="Incluir follow-up vencido")


class CRMStaleDealsTool(BaseTool):
    name = "crm_stale_deals"
    description = "Leads sem contato há N dias e follow-ups vencidos — a fila de trabalho do dia."
    input_model = CRMStaleDealsInput

    async def run(self, stale_days: int = 7, include_overdue: bool = True) -> dict:
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session

            async with async_session() as s:
                rows = await crm_service.work_queue(s, org_id, stale_days=stale_days)
            unengaged = [{"deal_id": r["deal_id"], "lead_name": r["lead_name"],
                          "lead_email": r["lead_email"], "lead_phone": r["lead_phone"],
                          "stage": r["stage"], "value": r["value"],
                          "days_since_contact": r["days_since_contact"]}
                         for r in rows if r["is_unengaged"]]
            overdue = [{"deal_id": r["deal_id"], "lead_name": r["lead_name"],
                        "lead_email": r["lead_email"], "lead_phone": r["lead_phone"],
                        "stage": r["stage"], "value": r["value"],
                        "follow_up_due": r["follow_up_due"], "note": r["note"],
                        "days_overdue": r["days_overdue"]}
                       for r in rows if include_overdue and r["follow_up_due"]]
            return {"ok": True, "stale_days": stale_days, "unengaged": unengaged,
                    "unengaged_count": len(unengaged), "overdue": overdue,
                    "overdue_count": len(overdue)}
        except Exception as e:
            logger.warning("CRM stale deals failed: %s", e)
            return {"ok": False, "error": str(e)}


class CRMDeleteDealInput(BaseModel):
    deal_id: str = Field(description="ID do deal a remover")
    confirm: bool = Field(default=False, description="Tem que ser true — remoção é irreversível")


class CRMDeleteDealTool(BaseTool):
    name = "crm_delete_deal"
    description = ("Remove um deal do CRM. Irreversível — só o gerente de vendas tem esta "
                   "ferramenta. Exige confirm=true.")
    input_model = CRMDeleteDealInput

    async def run(self, deal_id: str, confirm: bool = False) -> dict:
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        if not confirm:
            return {"ok": False, "error": "remoção exige confirm=true"}
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session

            async with async_session() as s:
                label = await crm_service.delete_deal(s, org_id, deal_id)
                await s.commit()
                return {"ok": True, "deleted": deal_id, "was": label}
        except LookupError:
            return {"ok": False, "error": "deal não encontrado"}
        except Exception as e:
            logger.warning("CRM delete failed %s", e)
            return {"ok": False, "error": str(e)}


class CRMPipelineStatsInput(BaseModel):
    pipeline: str = Field(default="", description="Filtra por pipeline (vazio = todos)")


class CRMPipelineStatsTool(BaseTool):
    name = "crm_pipeline_stats"
    description = ("Resumo do pipeline do CRM: contagem e valor por etapa, taxa de conversão, "
                   "ticket médio, won/lost e custo. Somente leitura, já escopado na sua org — "
                   "não precisa passar org_id.")
    input_model = CRMPipelineStatsInput

    async def run(self, pipeline: str = "") -> dict:
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        try:
            from aios.core import crm_service
            from aios.db.engine import async_session
            from aios.db.models import CrmDeal
            from sqlalchemy import select as _sel

            async with async_session() as s:
                q = _sel(CrmDeal).where(CrmDeal.org_id == org_id)
                if pipeline:
                    q = q.where(CrmDeal.pipeline == pipeline)
                rows = (await s.execute(q)).scalars().all()
                alerts = await crm_service.discount_alerts(s, org_id, days=7)

            by_stage: dict[str, int] = {}
            value_by_stage: dict[str, float] = {}
            source_mix: dict[str, int] = {}
            won = lost = 0
            won_value = 0.0
            total_cost = 0.0
            for r in rows:
                st = crm_service.canonical_stage(r.stage)
                by_stage[st] = by_stage.get(st, 0) + 1
                value_by_stage[st] = round(value_by_stage.get(st, 0.0) + (r.value or 0.0), 2)
                source_mix[r.source] = source_mix.get(r.source, 0) + 1
                total_cost += r.cost_usd or 0.0
                if st == "closed_won":
                    won += 1
                    won_value += r.value or 0.0
                elif st == "closed_lost":
                    lost += 1

            closed = won + lost
            return {
                "ok": True, "total_deals": len(rows), "by_stage": by_stage,
                "value_by_stage": value_by_stage, "open_deals": len(rows) - closed,
                "won": won, "lost": lost,
                "win_rate": round(won / closed, 3) if closed else None,
                "avg_deal_value": round(won_value / won, 2) if won else None,
                "won_value": round(won_value, 2), "by_source": source_mix,
                "total_cost_usd": round(total_cost, 4),
                "discount_alerts_7d": alerts,
            }
        except Exception as e:
            logger.warning("CRM pipeline stats failed %s", e)
            return {"ok": False, "error": str(e)}


TOOL_REGISTRY["crm_create_deal"] = {"code_reference": "aios.tools.crm.CRMTool"}
TOOL_REGISTRY["crm_update_deal"] = {"code_reference": "aios.tools.crm.CRMUpdateTool"}
TOOL_REGISTRY["crm_merge_deals"] = {"code_reference": "aios.tools.crm.CRMMergeTool"}
TOOL_REGISTRY["crm_list_deals"] = {"code_reference": "aios.tools.crm.CRMListDealsTool"}
TOOL_REGISTRY["crm_set_follow_up"] = {"code_reference": "aios.tools.crm.CRMSetFollowUpTool"}
TOOL_REGISTRY["crm_stale_deals"] = {"code_reference": "aios.tools.crm.CRMStaleDealsTool"}
TOOL_REGISTRY["crm_delete_deal"] = {"code_reference": "aios.tools.crm.CRMDeleteDealTool"}
TOOL_REGISTRY["crm_pipeline_stats"] = {"code_reference": "aios.tools.crm.CRMPipelineStatsTool"}
