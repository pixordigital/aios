"""Lead research tools — the prospector writes, the sales manager reviews.

Leads live in `crm_deals` with `source="lead_finder"` and stage `prospection`,
so the existing kanban, export and SDR handoff keep working without a second
store. The research-only fields (ICP, website, evidence) live in `extra_data`;
`lead_status` is the review state the dashboard and the manager filter on.
"""

import logging
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from pydantic import BaseModel, Field
from sqlalchemy import select

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

LEAD_SOURCE = "lead_finder"
LEAD_STATUSES = ("new", "approved", "rejected", "sent_to_sdr")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _public_url(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlsplit(raw)
        _ = parsed.port
    except ValueError:
        return ""
    if (parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None):
        return ""
    return raw


def _phone_digits(value: str) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _out(d) -> dict:
    ex = d.extra_data or {}
    return {
        "lead_id": d.id,
        "name": d.lead_name,
        "email": d.lead_email,
        "phone": d.lead_phone,
        "company": ex.get("company", ""),
        "website": ex.get("website", ""),
        "industry": ex.get("industry", ""),
        "location": ex.get("location", ""),
        "company_size": ex.get("company_size", ""),
        "fit_score": d.score,
        "status": ex.get("lead_status", "new"),
        "icp": ex.get("icp", ""),
        "batch": ex.get("batch", ""),
        "source_url": ex.get("source_url", ""),
        "field_evidence": ex.get("field_evidence", {}),
        "notes": ex.get("notes", ""),
        "stage": d.stage,
        "assigned_agent_id": d.agent_id,
    }


def _org(tool) -> str:
    return getattr(tool, "_org_id", "") or ""


async def _load(org_id: str):
    from aios.db.engine import async_session
    from aios.db.models import CrmDeal

    async with async_session() as s:
        rows = (
            await s.execute(
                select(CrmDeal)
                .where(CrmDeal.org_id == org_id, CrmDeal.source == LEAD_SOURCE)
                .order_by(CrmDeal.created_at.desc())
                .limit(2000)
            )
        ).scalars().all()
    return rows


def _matches(d, q="", status="", batch="", industry="", min_score=0) -> bool:
    ex = d.extra_data or {}
    if status and ex.get("lead_status", "new") != status:
        return False
    if batch and ex.get("batch", "") != batch:
        return False
    if industry and industry.lower() not in (ex.get("industry", "") or "").lower():
        return False
    if (d.score or 0) < min_score:
        return False
    if q:
        hay = " ".join(str(v) for v in (
            d.lead_name, d.lead_email, d.lead_phone, ex.get("company", ""),
            ex.get("website", ""), ex.get("location", ""),
        )).lower()
        if q.lower() not in hay:
            return False
    return True


class LeadSaveInput(BaseModel):
    name: str = Field(description="Nome da empresa ou do contato (obrigatório)")
    email: str = Field(default="", description="Email público de contato")
    phone: str = Field(default="", description="Telefone público, com DDI")
    company: str = Field(default="", description="Empresa, se o nome for da pessoa")
    role: str = Field(default="", description="Cargo do contato, se pessoa")
    website: str = Field(default="", description="Site oficial")
    industry: str = Field(default="", description="Setor/nicho")
    location: str = Field(default="", description="Cidade/UF/país")
    company_size: str = Field(default="", description="1-10|11-50|51-200|200+")
    fit_score: int = Field(default=0, ge=0, le=100, description="Aderência ao ICP, 0-100")
    icp: str = Field(description="Perfil de cliente ideal que originou esta busca")
    batch: str = Field(default="", description="Nome do lote/busca (default: o ICP)")
    source_url: str = Field(description="URL pública http(s) da evidência usada na revisão")
    notes: str = Field(default="", description="Evidência curta: por que este lead adere ao ICP")


class LeadSaveTool(BaseTool):
    name = "lead_save"
    description = (
        "Salva um lead pesquisado no CRM (etapa prospecção, fonte lead_finder). "
        "Deduplica por email ou nome+site. Use uma vez por lead."
    )
    input_model = LeadSaveInput

    async def run(
        self,
        name: str,
        icp: str,
        email: str = "",
        phone: str = "",
        company: str = "",
        role: str = "",
        website: str = "",
        industry: str = "",
        location: str = "",
        company_size: str = "",
        fit_score: int = 0,
        batch: str = "",
        source_url: str = "",
        notes: str = "",
    ) -> dict:
        org_id = _org(self)
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        name = (name or "").strip()
        if not name:
            return {"ok": False, "error": "name é obrigatório"}
        if not (email or phone or website):
            return {"ok": False, "error": "informe ao menos email, telefone ou site"}
        if not (icp or "").strip():
            return {"ok": False, "error": "icp é obrigatório"}

        email = (email or "").strip()
        phone = (phone or "").strip()
        website_raw = (website or "").strip()
        website = _public_url(website_raw)
        source_url = _public_url(source_url)
        if not source_url:
            return {"ok": False, "error": "source_url pública http(s) é obrigatória para revisão"}
        if website_raw and not website:
            return {"ok": False, "error": "website deve ser uma URL pública http(s) válida"}
        if email and not _EMAIL_RE.fullmatch(email):
            return {"ok": False, "error": "email inválido"}
        digits = _phone_digits(phone)
        if phone and not 8 <= len(digits) <= 15:
            return {"ok": False, "error": "telefone inválido: use de 8 a 15 dígitos"}

        from aios.db.engine import async_session
        from aios.db.models import CrmDeal

        email_l = (email or "").strip().lower()
        website_l = (website or "").strip().lower().rstrip("/")
        # shortcut: dedupe compares the org's leads in Python; switch to a
        # unique index on (org_id, lower(email)) / (org_id, website, name) past ~10k leads.
        async with async_session() as s:
            existing = (
                await s.execute(
                    select(CrmDeal).where(
                        CrmDeal.org_id == org_id, CrmDeal.source == LEAD_SOURCE
                    )
                )
            ).scalars().all()
            for d in existing:
                ex = d.extra_data or {}
                same_email = bool(email_l) and (d.lead_email or "").strip().lower() == email_l
                same_site = (
                    bool(website_l)
                    and (ex.get("website", "") or "").lower().rstrip("/") == website_l
                    and (d.lead_name or "").strip().casefold() == name.casefold()
                )
                if same_email or same_site:
                    return {"ok": True, "duplicate": True, "lead": _out(d)}

            d = CrmDeal(
                org_id=org_id,
                lead_name=name,
                lead_email=(email or "").strip(),
                lead_phone=(phone or "").strip(),
                stage="prospection",
                score=max(0, min(100, int(fit_score or 0))),
                source=LEAD_SOURCE,
                agent_id=getattr(self, "_agent_id", "") or None,
                extra_data={
                    "company": company,
                    "role": role,
                    "website": website,
                    "industry": industry,
                    "location": location,
                    "company_size": company_size,
                    "icp": icp.strip(),
                    "batch": (batch or icp).strip(),
                    "source_url": source_url,
                    "field_evidence": {
                        "email": ({"status": "source_cited_unverified", "source": source_url}
                                  if email else {"status": "missing"}),
                        "phone": ({"status": "source_cited_unverified", "source": source_url}
                                  if phone else {"status": "missing"}),
                        "website": ({"status": "source_cited_unverified", "source": source_url}
                                    if website else {"status": "missing"}),
                    },
                    "notes": notes,
                    "lead_status": "new",
                    "found_at": _now().isoformat(),
                    "found_by_agent_id": getattr(self, "_agent_id", "") or "",
                },
            )
            s.add(d)
            await s.commit()
            await s.refresh(d)
        return {"ok": True, "duplicate": False, "lead": _out(d)}


class LeadListInput(BaseModel):
    q: str = Field(default="", description="Busca em nome, email, telefone, empresa, site")
    status: str = Field(default="", description="new|approved|rejected|sent_to_sdr (vazio = todos)")
    batch: str = Field(default="", description="Filtra por lote/busca")
    industry: str = Field(default="", description="Filtra por setor")
    min_score: int = Field(default=0, ge=0, le=100, description="Score mínimo de aderência")
    limit: int = Field(default=50, ge=1, le=200)


class LeadListTool(BaseTool):
    name = "lead_list"
    description = "Lista leads pesquisados com filtros — usado pelo gerente de vendas para revisar o lote."
    input_model = LeadListInput

    async def run(
        self,
        q: str = "",
        status: str = "",
        batch: str = "",
        industry: str = "",
        min_score: int = 0,
        limit: int = 50,
    ) -> dict:
        org_id = _org(self)
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        rows = await _load(org_id)
        out = [
            _out(d) for d in rows
            if _matches(d, q=q, status=status, batch=batch,
                        industry=industry, min_score=min_score)
        ][:limit]
        return {"ok": True, "count": len(out), "leads": out}


class LeadReviewInput(BaseModel):
    lead_ids: list[str] = Field(description="IDs retornados por lead_list/lead_save")
    status: str = Field(description="approved|rejected; o dashboard cria a tarefa auditável de handoff")
    sdr_agent_id: str = Field(default="", description="Compatibilidade; encaminhamento agora é feito pelo dashboard")
    reason: str = Field(default="", description="Motivo da decisão, para a trilha")


class LeadReviewTool(BaseTool):
    name = "lead_review"
    description = (
        "Gerente de vendas aprova ou rejeita leads. O handoff para SDR é feito "
        "pela ação humana do dashboard, que cria uma tarefa auditável."
    )
    input_model = LeadReviewInput

    async def run(
        self,
        lead_ids: list[str],
        status: str,
        sdr_agent_id: str = "",
        reason: str = "",
    ) -> dict:
        org_id = _org(self)
        if not org_id:
            return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
        if status == "sent_to_sdr":
            return {"ok": False, "error": "use a revisão do dashboard para encaminhar ao SDR; ela cria a tarefa auditável"}
        if status not in ("approved", "rejected"):
            return {"ok": False, "error": f"status inválido: {status}"}
        ids = {i for i in (lead_ids or []) if i}
        if not ids:
            return {"ok": False, "error": "lead_ids vazio"}

        from aios.db.engine import async_session
        from aios.db.models import Agent, CrmDeal

        changed, skipped = [], []
        async with async_session() as s:
            rows = (
                await s.execute(
                    select(CrmDeal).where(
                        CrmDeal.org_id == org_id,
                        CrmDeal.source == LEAD_SOURCE,
                        CrmDeal.id.in_(ids),
                    )
                )
            ).scalars().all()
            found = {d.id for d in rows}
            skipped = sorted(ids - found)
            if sdr_agent_id:
                sdr = await s.get(Agent, sdr_agent_id)
                if not sdr or sdr.org_id != org_id:
                    return {"ok": False, "error": "SDR não existe nesta org"}
            for d in rows:
                ex = dict(d.extra_data or {})
                if ex.get("lead_status") == "sent_to_sdr":
                    skipped.append(d.id)  # handoff already created its SDR task
                    continue
                ex["lead_status"] = status
                ex["reviewed_by_agent_id"] = getattr(self, "_agent_id", "") or ""
                ex["reviewed_at"] = _now().isoformat()
                if reason:
                    ex["review_reason"] = reason
                d.extra_data = ex
                changed.append(d.id)
            await s.commit()
        return {"ok": True, "changed": changed, "skipped": skipped, "status": status}


TOOL_REGISTRY["lead_save"] = {"code_reference": "aios.tools.leads.LeadSaveTool"}
TOOL_REGISTRY["lead_list"] = {"code_reference": "aios.tools.leads.LeadListTool"}
TOOL_REGISTRY["lead_review"] = {"code_reference": "aios.tools.leads.LeadReviewTool"}
