"""AIOS Dashboard — Jinja2 server-rendered UI.

Auth: All /dashboard/* paths (except login/register/logout) are protected
by middleware in main.py. If adding static files, mount them under
/dashboard/static/ and add the path to AUTH_EXEMPT in main.py.
Currently all CSS/JS is inline or CDN-loaded — no local static files.
"""

import asyncio
import json
import logging
import os
import shutil
import subprocess
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from urllib.parse import quote, urlencode, urlsplit

from aios.dashboard.forms import ffile, fstr

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, StreamingResponse
from jinja2 import Environment, FileSystemLoader
from sqlalchemy import case, delete as _sa_delete, func, select
from sqlalchemy.exc import IntegrityError as _IntegrityError
from sqlalchemy.orm import selectinload

from aios.db.backend import db_session
from aios.db.models import Agent, AgentInstance, ChannelConnection, Conversation, Invitation, Message, Organization, Team, User, is_pixor_slug, team_agents
from aios.core.audit import log_audit
from aios.templates import TEMPLATES, apply_template
from aios.api.deps import COOKIE_NAME, create_jwt_token
from aios.config import settings
from aios.config import MODEL_COST_IN_OUT as MODEL_PRICING
from aios.config import MODEL_TIERS as _MODEL_TIERS_LADDER

# (model id, short label) pairs for the agent-form tier selects; derived from
# the runtime ladder so the form can never offer a tier the router rejects.
TIER_LADDER = [(m, m.split("/")[-1].replace("gpt-4.1-", "").replace("gpt-", "").replace(":free", " free")) for m in _MODEL_TIERS_LADDER]

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

_env = Environment(
    loader=FileSystemLoader(str(Path(__file__).parent / "templates")),
    autoescape=True,
)

# ─── Helpers ───

TOOL_DESCRIPTIONS = {
    "calculator": "Expressões matemáticas, avaliação segura",
    "web_search": "Buscar na web",
    "send_email": "Enviar mensagens por e-mail",
    "read_file": "Ler arquivos enviados por ID do artefato",
    "current_datetime": "Obter data/hora UTC atual com fuso",
    "http_get": "Buscar URLs HTTPS",
    "http_request": "Requisições HTTP (Evolution WhatsApp, APIs)",
    "crm_create_deal": "Criar deal no CRM (100% IA)",
    "crm_update_deal": "Atualizar stage do deal (HITL se >R$5k)",
    "lead_score": "Score BANT + qualificação",
    "lead_save": "Salvar lead pesquisado (Prospector)",
    "lead_list": "Listar leads por lote/status/score",
    "lead_review": "Aprovar ou rejeitar lead (handoff ao SDR é pelo dashboard)",
    "read_emails": "Ler e-mails da conta Gmail conectada",
    "draft_email_reply": "Rascunhar resposta a um e-mail Gmail (não envia)",
    "list_unanswered_whatsapp": "Listar WhatsApp pendentes (sem resposta do assistente)",
}


LOCAL_MODELS = [
    ("openai-direct/gpt-4o", 2.50, 10.00),
    ("openai-direct/gpt-4o-mini", 0.15, 0.60),
    ("anthropic-direct/claude-sonnet-4-20250514", 3.00, 15.00),
    ("anthropic-direct/claude-3.5-haiku", 0.25, 1.25),
    ("ollama/llama3", 0.0, 0.0),
    ("ollama/mistral", 0.0, 0.0),
    ("ollama/qwen2.5", 0.0, 0.0),
    ("opencode/deepseek-v4", 0.0, 0.0),
    ("opencode/deepseek-v4-flash", 0.0, 0.0),
]


def _catalog_models(catalog: list[dict]) -> list[dict]:
    """Chat models from the OpenRouter catalog, newest first.

    ``:free`` variants are kept (operators use them for testing); they stay
    distinguishable by their id suffix and are rate-limited. ``:batch`` is
    excluded because it is a different execution mode, not a cheaper model.
    A model without a text output modality or a price cannot be costed, so it
    is skipped.
    """
    models = []
    for item in catalog:
        model_id = item.get("id") or ""
        if not model_id or model_id.endswith(":batch"):
            continue
        arch = item.get("architecture") or {}
        outputs = arch.get("output_modalities") or []
        if outputs and "text" not in outputs:
            continue
        pricing = item.get("pricing") or {}
        try:
            inp = float(pricing["prompt"]) * 1e6
            out = float(pricing["completion"]) * 1e6
        except (KeyError, TypeError, ValueError):
            continue
        models.append({
            "model": model_id,
            "name": item.get("name") or model_id,
            "input": round(inp, 4),
            "output": round(out, 4),
            "context": item.get("context_length") or 0,
            "created": item.get("created") or 0,
        })
    models.sort(key=lambda m: (-m["created"], m["model"]))
    return models


def _cost_estimate(model: str, tokens: int = 4096) -> float:
    if model in MODEL_PRICING:
        inp, out = MODEL_PRICING[model]
        return round((inp * tokens / 1000 + out * tokens / 1000 * 0.5) / 100, 2)
    return 0.0


def _compatible_agent_types(agent_type: str) -> list[str]:
    """Recommend compatible teammates for a given agent type."""
    MAP = {
        "orchestrator": ["manager", "sdr", "closer", "support", "data_analyst", "data_scientist", "deal_auditor", "pricing_guardian", "evidence_compiler", "performance_watcher", "human_auditor", "custom"],
        "manager": ["orchestrator", "sdr", "closer", "support", "data_analyst", "data_scientist", "deal_auditor", "pricing_guardian", "custom"],
        "sdr": ["closer", "support", "manager", "pricing_guardian", "custom"],
        "lead_finder": ["sdr", "closer", "manager", "custom"],
        "closer": ["sdr", "support", "manager", "deal_auditor", "custom"],
        "support": ["sdr", "closer", "manager", "custom"],
        "data_analyst": ["data_scientist", "performance_watcher", "manager", "custom"],
        "data_scientist": ["data_analyst", "performance_watcher", "manager", "custom"],
        "deal_auditor": ["pricing_guardian", "evidence_compiler", "human_auditor", "manager", "custom"],
        "pricing_guardian": ["deal_auditor", "closer", "manager", "custom"],
        "evidence_compiler": ["deal_auditor", "human_auditor", "manager", "custom"],
        "performance_watcher": ["data_analyst", "data_scientist", "manager", "custom"],
        "human_auditor": ["deal_auditor", "evidence_compiler", "manager", "custom"],
        "media_manager": ["market_intelligence", "content_strategist", "content_producer", "custom"],
        "market_intelligence": ["content_strategist", "content_producer", "media_manager", "custom"],
        "content_strategist": ["content_producer", "market_intelligence", "media_manager", "custom"],
        "content_producer": ["content_strategist", "media_manager", "market_intelligence", "custom"],
        "custom": ["orchestrator", "manager", "sdr", "closer", "support", "data_analyst", "data_scientist", "deal_auditor", "pricing_guardian", "evidence_compiler", "performance_watcher", "human_auditor"],
    }
    return MAP.get(agent_type, ["custom"])


def _orchestrator_recommendation(agent_ids: list) -> str | None:
    """Suggest which agent should be orchestrator based on team composition."""
    priority = ["orchestrator", "manager", "closer", "sdr", "data_scientist", "custom", "support", "data_analyst"]
    for p in priority:
        for a in agent_ids:
            if a.agent_type == p:
                return a.id
    return None


def _team_compatibility(agents: list) -> dict:
    """Score team compatibility 0-100."""
    if not agents or len(agents) < 2:
        return {"score": 0, "issues": ["Precisa de pelo menos 2 agentes"]}
    types = [a.agent_type for a in agents]
    score = 100
    issues = []
    if len(types) != len(set(types)):
        score -= 20
        issues.append("Tipos de agente duplicados — considere diversificar as funções")
    if any(t == "data_scientist" for t in types) and "data_analyst" not in types:
        score -= 10
        issues.append("Cientista de Dados funciona melhor em par com um Analista de Dados")
    if any(t == "sdr" for t in types) and "closer" not in types:
        score -= 15
        issues.append("Equipe SDR sem Closer para completar o funil de vendas")
    drafted = [a for a in agents if a.status != "active"]
    if drafted:
        score -= 10 * len(drafted)
        issues.append(f"{len(drafted)} {('agente não implantado' if len(drafted) == 1 else 'agentes não implantados')}")
    return {"score": max(score, 0), "issues": issues}


# Stateless read/compute tools are designed for sharing across agents —
# ToolEngine instantiates per call, no locks, no exclusive handles.
# Flagging them as "contenção" false-positives on every normal team.
_SHARED_TOOLS = frozenset({
    "http_request", "http_get", "read_file", "transcribe", "current_datetime",
    "python_sandbox", "calculator", "sql_query", "rag_search", "web_search",
    "ask_team_manager", "notify_human", "lead_score", "etl_url", "transform",
    "if_branch", "wait", "load_project_skills", "crm_pipeline_stats",
    "crm_list_deals", "crm_stale_deals",
})


def _tool_conflicts(tools_list: list[list[str]], types_list: list[str] | None = None) -> list[str]:
    """Detect tool conflicts across agents (shared stateless tools excluded).

    Same-type agents may share a non-shared tool (e.g. 3 SDRs): contention
    only counts when the holder's type differs from the later agent's type.
    Without ``types_list`` every second holder conflicts (back-compat).
    """
    all_tools: dict[str, int] = {}
    conflicts = []
    for i, tl in enumerate(tools_list):
        for t in tl or []:
            if t in _SHARED_TOOLS:
                continue
            if t not in all_tools:
                all_tools[t] = i
                continue
            first = all_tools[t]
            if first == i:
                continue
            if (
                types_list is not None
                and i < len(types_list)
                and first < len(types_list)
                and types_list[i] == types_list[first]
            ):
                continue
            conflicts.append(f"Ferramenta '{t}' usada por vários agentes — pode causar contenção")
    return list(set(conflicts))


async def _agent_name_taken(db, org_id: str, name: str, exclude_id: str = "") -> bool:
    """Friendly pre-check mirroring uq_agents_org_name (DB constraint)."""
    q = select(Agent.id).where(Agent.org_id == org_id, Agent.name == name)
    if exclude_id:
        q = q.where(Agent.id != exclude_id)
    return (await db.execute(q)).scalars().first() is not None


def _strategy_label(value: str) -> str:
    """Human-readable label for a routing strategy DB value."""
    LABELS = {
        "supervisor": "Supervisor",
        "round_robin": "Rodízio",
        "broadcast": "Broadcast",
        "semantic": "Semântica",
    }
    return LABELS.get(value, value)


def _plan_label(value: str) -> str:
    """Human-readable label for a plan key."""
    from aios.config import PLANS
    return str(PLANS.get(value, {}).get("name", value))


def _agent_type_label(value: str) -> str:
    """Human-readable label for an agent type DB value."""
    LABELS = {
        "custom": "Personalizado",
        "personal_assistant": "Assistente Pessoal",
        "orchestrator": "Orquestrador",
        "manager": "Gerente",
        "sdr": "SDR",
        "lead_finder": "Prospector de Leads",
        "closer": "Closer",
        "support": "Suporte",
        "data_analyst": "Analista de Dados",
        "data_scientist": "Cientista de Dados",
        "deal_auditor": "Deal Auditor",
        "pricing_guardian": "Pricing Guardian",
        "evidence_compiler": "Evidence Compiler",
        "performance_watcher": "Performance Watcher",
        "human_auditor": "Human Auditor",
        "media_manager": "Media Manager",
        "market_intelligence": "Inteligência de Mercado",
        "content_strategist": "Estrategista de Conteúdo",
        "content_producer": "Produtor de Conteúdo",
        "car_dealership_us_lead_capture": "Concessionária (EUA) — Captação de Leads",
        "car_dealership_us_lead_follow_up": "Concessionária (EUA) — Follow-up de Leads",
    }
    return LABELS.get(value, value)


def _channel_type_label(value: str) -> str:
    """Human-readable label for a channel type DB value."""
    LABELS = {
        "web": "Web Chat",
        "evolution": "WhatsApp (Evolution)",
        "slack": "Slack",
        "telegram": "Telegram",
        "email": "E-mail",
        "voice": "Voz",
    }
    return LABELS.get(value, value)


_CHANNEL_TYPE_DESCRIPTIONS = {
    "web": "Chat em tempo real no navegador, sem configuração — para testar o agente ou atender direto na web.",
    "evolution": "WhatsApp dos clientes via Evolution: Baileys (QR, instável) ou Meta Cloud oficial (recomendado para produção).",
    "slack": "Agente dentro do Slack da sua equipe — responde em DMs e canais do workspace.",
    "telegram": "Bot do Telegram — conversa direta com clientes ou equipe, via token do BotFather.",
    "email": "Caixa de e-mail conectada (IMAP/SMTP) — o agente lê e responde os e-mails recebidos.",
    "voice": "Chamadas de voz para SDR e suporte: o agente fala (TTS) e ouve (STT); sem bridge/provedor, chamadas ficam queued.",
}


def _channel_type_description(value: str) -> str:
    """One-line purpose of a channel type, shown on the channels menu/form."""
    return _CHANNEL_TYPE_DESCRIPTIONS.get(value, "")


def _channel_purpose(channel, agent_name: str = "", team_name: str = "") -> str:
    """Per-channel purpose line for the channels menu: what THIS created
    channel is for (label/config) + who answers on it (binding). Routing
    facts mirror slack_webhook._find_connection (primary vs "__" collab
    connections) and jobs dispatch (agent wins over team; neither bound
    means nobody answers)."""
    cfg = channel.config or {}
    ctype = channel.channel_type or ""
    label = (channel.label or "").strip()
    slug = label.removeprefix("Slack #").removeprefix("#").strip().lower()

    def human(s: str) -> str:
        return s.replace("__", " ").replace("-", " ").replace("_", " ").strip()

    if ctype == "slack" and cfg.get("slack_1on1"):
        purpose = "DM 1:1 do Slack (relatórios e avisos ao humano)"
    elif ctype == "slack" and slug.startswith("dept-"):
        purpose = f"Canal do departamento {human(slug[5:])} no Slack"
    elif ctype == "slack" and slug.startswith("collab-"):
        base, _, team_key = slug.partition("__")
        purpose = f"Canal de colaboração {human(base[7:])} no Slack"
        if team_key:
            purpose += f" — conexão {team_name or human(team_key)} (mensagem recebida vai para a principal; esta serve às saídas da equipe)"
    elif ctype == "slack" and slug.startswith("company-"):
        purpose = f"Canal geral da empresa no Slack — {human(slug[8:])}"
    elif ctype == "slack" and slug.startswith("org-"):
        purpose = f"Canal organizacional no Slack — {human(slug[4:])}"
    elif ctype == "slack" and slug.startswith("privacy-"):
        purpose = f"Canal de privacidade e governança no Slack — {human(slug[8:])}"
    elif ctype == "slack" and slug.startswith("project-"):
        purpose = f"Canal do projeto {human(slug[8:])} no Slack"
    elif ctype == "slack" and slug.startswith("security-"):
        purpose = f"Canal de segurança no Slack — {human(slug[9:])}"
    elif ctype == "slack" and slug == "leadership":
        purpose = "Canal da liderança no Slack"
    elif ctype == "slack":
        purpose = f"Canal #{slug} no Slack" if slug else "Canal do Slack"
    elif ctype == "evolution":
        provider = cfg.get("provider") or "baileys"
        prov = "Meta Cloud oficial" if provider == "meta" else "Baileys/QR (instável)"
        inst = cfg.get("instance") or "?"
        purpose = f"WhatsApp (instância {inst}, {prov})"
    elif ctype == "telegram":
        purpose = "Bot do Telegram — conversa fixa no chat configurado" if cfg.get("chat_id") else "Bot do Telegram — responde a quem manda mensagem"
    elif ctype == "email":
        purpose = f"Caixa de e-mail {cfg['email']} (IMAP/SMTP)" if cfg.get("email") else "Caixa de e-mail (IMAP/SMTP)"
    elif ctype == "voice":
        purpose = f"Canal de voz ({cfg.get('provider') or 'self-hosted'})"
    elif ctype == "web":
        purpose = "Chat web no navegador"
    else:
        purpose = _CHANNEL_TYPE_DESCRIPTIONS.get(ctype, "")

    if agent_name and team_name:
        purpose += f" · agente {agent_name} atende (equipe {team_name} ligada, mas agente único tem prioridade)"
    elif agent_name:
        purpose += f" · agente {agent_name} atende"
    elif team_name:
        purpose += f" · equipe {team_name} atende"
    elif purpose:
        purpose += " · sem agente/equipe ligado — mensagens entram sem resposta automática"
    return purpose


def _status_label(value: str) -> str:
    """Human-readable label for an agent status DB value."""
    return "Ativo" if value == "active" else ("Rascunho" if value == "draft" else value)


_env.globals["cost_estimate"] = _cost_estimate
_env.globals["compatible_types"] = _compatible_agent_types
_env.globals["orchestrator_recommendation"] = _orchestrator_recommendation
_env.globals["team_compatibility"] = _team_compatibility
_env.globals["tool_conflicts"] = _tool_conflicts
_env.globals["tool_descriptions"] = TOOL_DESCRIPTIONS
_env.globals["strategy_label"] = _strategy_label
_env.globals["plan_label"] = _plan_label
_env.globals["agent_type_label"] = _agent_type_label
_env.globals["channel_type_label"] = _channel_type_label
_env.globals["channel_type_description"] = _channel_type_description
_env.globals["channel_type_descriptions"] = _CHANNEL_TYPE_DESCRIPTIONS
_env.globals["channel_purpose"] = _channel_purpose
_env.globals["status_label"] = _status_label


VIEW_MODE_COOKIE = "aios_view_mode"


async def _render(name: str, request: Request, **kw) -> str:
    t = _env.get_template(name)
    state = getattr(request, "state", None)
    orgs = None
    active_org_id = None
    is_sa = getattr(state, "is_superadmin", False) if state else False
    user_email = getattr(state, "user_email", None) if state else None
    user_id = getattr(state, "user_id", None) if state else None
    show_org_switcher = False
    if is_sa:
        show_org_switcher = True
        async with db_session() as db:
            orgs = (await db.execute(select(Organization).order_by(Organization.name))).scalars().all()
    elif (user_email or "").lower() == "pixordigital@gmail.com":
        show_org_switcher = True
        async with db_session() as db:
            orgs = (await db.execute(select(Organization).where(Organization.is_active == True).order_by(Organization.name))).scalars().all()
    elif user_id:
        # check memberships
        async with db_session() as db:
            from aios.db.models import OrganizationMembership
            mems = (await db.execute(select(OrganizationMembership).where(OrganizationMembership.user_id == user_id))).scalars().all()
            if len(mems) > 1:
                show_org_switcher = True
                org_ids = [m.org_id for m in mems]
                orgs = (await db.execute(select(Organization).where(Organization.id.in_(org_ids)).order_by(Organization.name))).scalars().all()
    active_org_id = getattr(state, "org_id", None) if state else None
    voice_enabled = False
    if active_org_id:
        listed = next((o for o in (orgs or []) if str(o.id) == str(active_org_id)), None)
        if listed is not None:
            voice_enabled = is_pixor_slug(listed.slug)
        else:
            async with db_session() as db:
                _org = await db.get(Organization, str(active_org_id))
                voice_enabled = bool(_org and is_pixor_slug(_org.slug))
    assistant_enabled = voice_enabled
    coach_enabled = True
    if active_org_id:
        try:
            from aios.core.coach import coach_enabled_for as _coach_on
            async with db_session() as db:
                _org_c = await db.get(Organization, str(active_org_id))
                coach_enabled = _coach_on(_org_c)
        except Exception:
            coach_enabled = True
    if "agent_templates" not in kw:
        kw["agent_templates"] = TEMPLATES
    view_mode = getattr(request, "cookies", {}).get(VIEW_MODE_COOKIE, "pro")
    return t.render({
        "request": request,
        "view_mode": view_mode,
        "user_email": user_email,
        "is_superadmin": is_sa,
        "internal_mode": settings.internal_mode,
        "billing_enabled": settings.billing_enabled,
        "is_impersonating": getattr(state, "is_impersonating", False) if state else False,
        "orgs": orgs,
        "active_org_id": active_org_id,
        "voice_enabled": voice_enabled,
        "is_pixor_org": voice_enabled,
        "assistant_enabled": assistant_enabled,
        "coach_enabled": coach_enabled,
        "show_org_switcher": show_org_switcher,
        **kw,
    })


@router.get("/toggle-mode")
async def toggle_view_mode(request: Request):
    current = request.cookies.get(VIEW_MODE_COOKIE, "pro")
    new_mode = "pro" if current == "simple" else "simple"
    referer = request.headers.get("referer") or "/dashboard"
    if new_mode == "simple" and any(seg in referer for seg in ["/sandbox", "/lab", "/contracts", "/control-center"]):
        referer = "/dashboard"
    resp = RedirectResponse(referer, status_code=303)
    resp.set_cookie(VIEW_MODE_COOKIE, new_mode, max_age=86400 * 365, path="/")
    return resp


@router.get("/view-mode/{mode}")
async def set_view_mode(request: Request, mode: str):
    target_mode = "pro" if mode in ["pro", "advanced", "avancado"] else "simple"
    referer = request.headers.get("referer") or "/dashboard"
    if target_mode == "simple" and any(seg in referer for seg in ["/sandbox", "/lab", "/contracts", "/control-center"]):
        referer = "/dashboard"
    resp = RedirectResponse(referer, status_code=303)
    resp.set_cookie(VIEW_MODE_COOKIE, target_mode, max_age=86400 * 365, path="/")
    return resp


# ─── Auth routes ───

def _safe_login_next(value: str) -> str:
    """Post-login landing: same-site /dashboard path only.

    Deep links (Slack buttons → /dashboard/crm etc.) survive the login
    round-trip via the aios_login_next cookie; open-redirect shapes
    (scheme/netloc/backslash/control chars) fall back to /dashboard.
    """
    if not value or "\\" in value or "\n" in value or "\r" in value:
        return "/dashboard"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return "/dashboard"
    if parts.path != "/dashboard" and not parts.path.startswith("/dashboard/"):
        return "/dashboard"
    return parts.path + (f"?{parts.query}" if parts.query else "")


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str = ""):
    return await _render("login.html", request, title="Entrar", error=error)


@router.post("/login", response_class=HTMLResponse)
async def login_action(request: Request, email: str = Form(...), password: str = Form(...), totp_code: str = Form(default="")):
    from aios.api.auth import (
        _DUMMY_HASH, _is_allowlisted, _is_login_allowed, _verify_password, _rate_limit,
    )
    from sqlalchemy import select
    import logging as _logging
    client_ip = request.client.host if request.client else "unknown"
    try:
        await _rate_limit(f"{email.lower().strip()}:{client_ip}")
    except HTTPException:
        return await login_page(request, error="Muitas tentativas de login. Tente novamente mais tarde.")
    async with db_session() as db:
        result = await db.execute(select(User).where(func.lower(User.email) == email.lower().strip()))
        user = result.scalar_one_or_none()
        # Burn the bcrypt cost for unknown addresses too, matching /api/auth/login:
        # without it the response time alone reveals which emails are registered.
        if not user:
            _verify_password(password, _DUMMY_HASH)
            return await login_page(request, error="E-mail ou senha inválidos")
        if not _verify_password(password, user.hashed_password):
            return await login_page(request, error="E-mail ou senha inválidos")
        if not _is_login_allowed(user.email):
            _logging.getLogger(__name__).warning(
                "dashboard login rejected for non-allowlisted account: %s", user.email
            )
            return await login_page(request, error="E-mail ou senha inválidos")
        if (
            not user.email_verified
            and user.role != "superadmin"
            and not settings.registration_enabled
            and not _is_allowlisted(user.email)
        ):
            # em beta fechado, exigir verificação antes de entrar
            return await login_page(request, error="Verifique seu e-mail antes de entrar. Reenviamos o link.")
        if getattr(user, "totp_enabled", False) and user.totp_secret:
            if not totp_code:
                return await login_page(request, error="Código 2FA obrigatório — preencha TOTP ou backup code")
            import pyotp
            totp_ok = pyotp.TOTP(user.totp_secret).verify(totp_code, valid_window=1)
            if not totp_ok:
                codes = getattr(user, "totp_backup_codes", None) or []
                if totp_code in codes:
                    codes.remove(totp_code)
                    user.totp_backup_codes = codes
                    await db.commit()
                else:
                    return await login_page(request, error="Código 2FA inválido")

        token = create_jwt_token(user.id, user.org_id)
        cookies = getattr(request, "cookies", {}) or {}
        nxt = cookies.get("aios_login_next", "") if hasattr(cookies, "get") else ""
        target = _safe_login_next(nxt) if isinstance(nxt, str) else "/dashboard"
        resp = RedirectResponse(target, status_code=303)
        resp.delete_cookie("aios_login_next", path="/dashboard")
        is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        resp.set_cookie(
            key=COOKIE_NAME, value=token,
            max_age=86400 * 7, httponly=True, secure=is_https, samesite="strict",
            path="/",
        )
        return resp


@router.get("/register")
async def register_page(request: Request):
    raise HTTPException(404, "Not found")


@router.post("/register")
async def register_action(request: Request):
    raise HTTPException(404, "Not found")

@router.get("/logout")
async def logout():
    resp = RedirectResponse("/dashboard/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME, path="/")
    resp.delete_cookie("arvo_token", path="/")
    return resp


@router.get("/sso/arvo")
async def sso_arvo(request: Request):
    from aios.integrations.arvo.routes import _require_enabled, SsoTicketRequest, sso_ticket
    _require_enabled()
    import httpx
    from aios.integrations.arvo.client import PATH_PREFIX

    async with db_session() as db:
        user = (await db.execute(select(User).where(User.id == request.state.user_id))).scalar_one_or_none()
    if not user or not user.org_id:
        raise HTTPException(403, "AIOS identity not provisioned for ARVO")
    role = "OWNER" if str(user.role).upper() == "SUPERADMIN" else str(user.role).upper()
    if role not in {"OWNER", "ADMIN", "MANAGER", "ANALYST", "OPERATOR", "VIEWER"}:
        role = "VIEWER"
    ticket = await sso_ticket(SsoTicketRequest(
        sub=str(user.id), email=user.email, org_id=str(user.org_id), role=role,
    ))
    async with httpx.AsyncClient(base_url=settings.arvo_base_url, timeout=5.0) as c:
        r = await c.post(
            f"{PATH_PREFIX}/sso-ticket",
            json={"ticket": ticket["ticket"], "nonce": ticket["nonce"], "key_id": ticket["key_id"]},
        )
    if r.status_code != 200:
        logger.warning("ARVO SSO exchange failed: %s", r.status_code)
        raise HTTPException(502, "Falha ao entrar no ARVO")
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp = RedirectResponse("/dashboard/arvo/control-center", status_code=303)
    resp.set_cookie(
        "arvo_token", r.json()["access_token"], max_age=3600,
        httponly=True, secure=is_https, samesite="strict", path="/",
    )
    return resp




async def _resolve_org_id(request: Request) -> str:
    """Get org_id from request state (set by cookie auth middleware)."""
    org_id = getattr(request.state, "org_id", None)
    if org_id:
        return org_id
    fallback = await _default_org_id()
    return fallback


async def _dashboard_tool_actor_context(request: Request) -> dict:
    """Best-effort actor context for dashboard tool execution. Fail closed if unresolved."""
    from aios.api.deps import get_dashboard_user

    user = await get_dashboard_user(request)
    if not user:
        return {"_unresolved": True}
    actor_departments: set[str] = set()
    is_founder = False
    granted_record_ids: set[str] = set()
    try:
        from aios.governance.ocp import DepartmentMember

        async with db_session() as db:
            rows = (
                await db.execute(
                    select(DepartmentMember.department_id).where(
                        DepartmentMember.org_id == user.org_id,
                        DepartmentMember.user_id == user.id,
                    )
                )
            ).scalars().all()
            actor_departments = {d for d in rows if d}
            org = await db.get(Organization, user.org_id)
            extra = (org.extra_data or {}) if org else {}
            is_founder = bool(extra.get("founder_user_id") == user.id or getattr(user, "role", "") == "owner")
            try:
                from aios.tools.rag_search import resolve_granted_record_ids

                granted_record_ids = await resolve_granted_record_ids(
                    str(getattr(user, "org_id", "") or ""),
                    str(getattr(user, "id", "") or ""),
                    db=db,
                )
            except Exception:
                granted_record_ids = set()
    except Exception:
        logger.debug("dashboard tool actor context lookup failed; failing closed", exc_info=True)
        return {"_unresolved": True}
    return {
        "actor_user_id": str(user.id or ""),
        "actor_departments": actor_departments,
        "is_founder": is_founder,
        "granted_record_ids": granted_record_ids,
    }


async def _default_org_id() -> str:
    async with db_session() as db:
        org = (await db.execute(select(Organization).where(Organization.slug == "pixor"))).scalar_one_or_none()
        if org:
            return org.id
        org = (await db.execute(select(Organization).where(Organization.slug == "default"))).scalar_one_or_none()
        return org.id if org else "none"


async def _org_filter(request: Request) -> str:
    """Get org_id for data filtering — from cookie if available, fallback to default."""
    org_id = getattr(request.state, "org_id", None) or await _default_org_id()
    return org_id


async def _voice_allowed(org_id: str) -> bool:
    """Voice agents exist only for the pixor org (hidden + disabled elsewhere)."""
    if not org_id:
        return False
    async with db_session() as db:
        org = await db.get(Organization, str(org_id))
        return bool(org and is_pixor_slug(org.slug))


# ─── Dashboard ───

@router.get("/one_person", response_class=HTMLResponse)
async def dashboard_one_person(request: Request):
    """OnePersonOS vision view: scaffold status, agent, routines, HITL (one-person onboarding slice)."""
    from aios.core.one_person_os import DIRS
    import os

    base = str(settings.app_data_dir) if getattr(settings, "app_data_dir", None) else os.getcwd()
    dirs = {d: os.path.isdir(os.path.join(base, d)) for d in DIRS}
    all_done = bool(base) and all(dirs.values())
    org_id = await _org_filter(request)
    agents_count = 0
    routines_count = 0
    pending_approvals_count = 0
    dlq_failures = []
    try:
        from aios.db.models import PendingAction
        from aios.core.routines import list_routines
        async with db_session() as db:
            agents_count = (await db.execute(select(func.count(Agent.id)).where(Agent.org_id == org_id, Agent.status == "active"))).scalar() or 0
            try:
                rows = await list_routines(db, org_id, include_disabled=True)
                routines_count = len(rows)
            except Exception:
                routines_count = 0
            pending_approvals_count = (await db.execute(
                select(func.count(PendingAction.id)).where(PendingAction.org_id == org_id, PendingAction.status == "pending")
            )).scalar() or 0
        # P2: org-scoped failed jobs needing human attention. Read-only, no payload exposure.
        from aios.core.dead_letter import list_dlq_for_org
        dlq_failures = await list_dlq_for_org(org_id, limit=5)
    except Exception:
        logger.debug("one_person counts failed", exc_info=True)
    return await _render(
        "one_person_os.html",
        request,
        dirs=dirs,
        all_done=all_done,
        base=base,
        agents_count=agents_count,
        routines_count=routines_count,
        pending_approvals_count=pending_approvals_count,
        dlq_failures=dlq_failures,
    )


@router.post("/one_person/init", response_class=HTMLResponse)
async def dashboard_one_person_init(request: Request):
    """Scaffold OnePersonOS dirs (reuse aios.core.one_person_os)."""
    from aios.core.one_person_os import scaffold_one_person_os
    import os

    base = str(settings.app_data_dir) if getattr(settings, "app_data_dir", None) else os.getcwd()
    try:
        scaffold_one_person_os(base)
    except Exception as e:
        logger.warning("one_person scaffold failed: %s", e)
    return RedirectResponse("/dashboard/one_person", status_code=303)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def dashboard_home(request: Request):
    org_id = await _org_filter(request)
    async with db_session() as db:
        ac = (await db.execute(select(func.count(Agent.id)).where(Agent.org_id == org_id))).scalar() or 0
        tc = (await db.execute(select(func.count(Team.id)).where(Team.org_id == org_id))).scalar() or 0
        cc = (await db.execute(select(func.count(Conversation.id)).where(Conversation.org_id == org_id))).scalar() or 0
        mc = (await db.execute(select(func.count(Message.id)).where(Message.org_id == org_id))).scalar() or 0
        teams = (await db.execute(
            select(Team).options(selectinload(Team.agents)).where(Team.org_id == org_id).order_by(Team.created_at.desc())
        )).scalars().all()
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        active_agents = [a for a in agents if a.status == "active"]
        active_cost = sum(_cost_estimate(a.llm_config.get("model", ""), a.llm_config.get("max_tokens", 4096)) for a in active_agents if a.llm_config)
        from aios.core.limits import get_monthly_usage
        usage_monthly = await get_monthly_usage(org_id, db)
        from aios.core.deployment import latest_instances

        deployments = await latest_instances(db, org_id, [a.id for a in agents])

        # ─── Business health KPIs ───
        kpi = {
            "open_pipeline_value": 0.0, "open_deals": 0,
            "closed_won_total": 0, "closed_lost_total": 0, "win_rate": None,
            "avg_deal": None, "handover_pending": 0,
            "previous_won_brl": 0.0, "revenue_mom_pct": None, "revenue_delta": 0.0,
            "cost_brl_month": 0.0, "margin_pct": None, "roas": None,
            "mission_count": 0, "mission_budgeted_count": 0,
            "mission_budget_usd": 0.0, "mission_spent_usd": 0.0,
            "mission_pct": None, "mission_remaining_usd": 0.0,
            "unanswered_questions": 0, "unanswered_conversations": 0,
        }
        try:
            from aios.db.models import CrmDeal
            _closed = ["closed_won", "closed_lost"]
            open_deals, open_value = (await db.execute(
                select(func.count(CrmDeal.id), func.coalesce(func.sum(CrmDeal.value), 0)).where(
                    CrmDeal.org_id == org_id, CrmDeal.stage.notin_(_closed),
                )
            )).one()
            kpi["open_deals"] = int(open_deals or 0)
            kpi["open_pipeline_value"] = round(float(open_value or 0), 2)
            closed_won, closed_won_value = (await db.execute(
                select(func.count(CrmDeal.id), func.coalesce(func.sum(CrmDeal.value), 0)).where(
                    CrmDeal.org_id == org_id, CrmDeal.stage == "closed_won",
                )
            )).one()
            kpi["closed_won_total"] = int(closed_won or 0)
            closed_won_value = float(closed_won_value or 0)
            kpi["closed_lost_total"] = int((await db.execute(
                select(func.count(CrmDeal.id)).where(CrmDeal.org_id == org_id, CrmDeal.stage == "closed_lost")
            )).scalar() or 0)
            _closed_total = kpi["closed_won_total"] + kpi["closed_lost_total"]
            kpi["win_rate"] = round(kpi["closed_won_total"] / _closed_total * 100, 1) if _closed_total else None
            kpi["avg_deal"] = round(closed_won_value / kpi["closed_won_total"], 2) if kpi["closed_won_total"] else None
        except Exception:
            logger.debug("CRM business KPIs failed", exc_info=True)
        try:
            kpi["handover_pending"] = int((await db.execute(
                select(func.count(Conversation.id)).where(
                    Conversation.org_id == org_id,
                    Conversation.extra_data["handover"]["status"].as_string() == "human",
                )
            )).scalar() or 0)
        except Exception:
            logger.debug("handover KPI failed", exc_info=True)
        try:
            _convs = (await db.execute(select(Conversation.extra_data).where(Conversation.org_id == org_id))).scalars().all()
            _unanswered_convs = 0
            for _extra in _convs:
                _questions = ((_extra or {}).get("unanswered_questions")) or []
                if not isinstance(_questions, list):
                    _questions = [_questions]
                if _questions:
                    _unanswered_convs += 1
                    kpi["unanswered_questions"] += len(_questions)
            kpi["unanswered_conversations"] = _unanswered_convs
        except Exception:
            logger.debug("unanswered KPI failed", exc_info=True)
        try:
            from aios.governance.mission import MISSION_TERMINAL_STATES, Mission
            _missions = (await db.execute(
                select(Mission).where(Mission.org_id == org_id, Mission.state.notin_(MISSION_TERMINAL_STATES))
            )).scalars().all()
            kpi["mission_count"] = len(_missions)
            _budgeted = [m for m in _missions if m.budget is not None]
            kpi["mission_budgeted_count"] = len(_budgeted)
            _budget_total = sum(float(m.budget or 0) for m in _budgeted)
            _spent_total = sum(float(((m.extra_data or {}).get("spent")) or 0.0) for m in _budgeted)
            kpi["mission_budget_usd"] = round(_budget_total, 2)
            kpi["mission_spent_usd"] = round(_spent_total, 2)
            kpi["mission_pct"] = round(_spent_total / _budget_total * 100, 1) if _budget_total else None
            kpi["mission_remaining_usd"] = round(_budget_total - _spent_total, 2) if _budget_total else 0.0
        except Exception:
            logger.debug("mission KPIs failed", exc_info=True)

        # Business revenue KPI: monthly closed-won revenue vs SalesGoal target.
        try:
            from aios.core.sales_goals import current_month, month_progress
            goal_progress = await month_progress(db, org_id)
            month_label = current_month()
        except Exception:
            logger.debug("revenue goal progress failed", exc_info=True)
            goal_progress = {
                "target_brl": 0.0, "won_brl": 0.0, "deals_won": 0, "pct": 0.0,
                "remaining_brl": 0.0, "expected_brl": 0.0, "projected_brl": 0.0,
                "status": "no_goal",
            }
            try:
                from aios.core.sales_goals import current_month
                month_label = current_month()
            except Exception:
                import datetime as _dt
                month_label = _dt.date.today().strftime("%Y-%m")

        # Revenue month-over-month + LLM/WhatsApp cost + margin + ROAS.
        try:
            from sqlalchemy import or_
            from aios.core.sales_goals import _month_bounds
            from aios.db.models import CrmDeal
            import datetime as _dt

            _today = _dt.date.today()
            _first_this_month = _today.replace(day=1)
            _prev_ym = (_first_this_month - _dt.timedelta(days=1)).strftime("%Y-%m")
            _prev_start, _prev_end = _month_bounds(_prev_ym)
            _prev_won = float((await db.execute(
                select(func.coalesce(func.sum(CrmDeal.value), 0)).where(
                    CrmDeal.org_id == org_id, CrmDeal.stage == "closed_won",
                    or_(
                        (CrmDeal.close_date.is_not(None)) & (CrmDeal.close_date >= _prev_start) & (CrmDeal.close_date < _prev_end),
                        (CrmDeal.close_date.is_(None)) & (CrmDeal.updated_at >= _prev_start) & (CrmDeal.updated_at < _prev_end),
                    ),
                )
            )).scalar() or 0.0)
            _current_won = float(goal_progress.get("won_brl") or 0)
            kpi["previous_won_brl"] = round(_prev_won, 2)
            kpi["revenue_delta"] = round(_current_won - _prev_won, 2)
            kpi["revenue_mom_pct"] = round((_current_won - _prev_won) / _prev_won * 100, 1) if _prev_won else None
        except Exception:
            logger.debug("revenue month-over-month KPI failed", exc_info=True)
        try:
            _cost_brl = float((usage_monthly or {}).get("total_cost_all") or 0.0) * 5.5  # FX 1 USD = R$5.5, same as template
            _revenue_brl = float(goal_progress.get("won_brl") or 0.0)
            kpi["cost_brl_month"] = round(_cost_brl, 2)
            kpi["margin_pct"] = round((_revenue_brl - _cost_brl) / _revenue_brl * 100, 1) if _revenue_brl else None
            kpi["roas"] = round(_revenue_brl / _cost_brl, 2) if _cost_brl else None
        except Exception:
            logger.debug("margin/ROAS KPIs failed", exc_info=True)

        # ─── Needs-you queue: approvals waiting on a human ───
        needs_you = {
            "approvals": [],
            "approval_count": 0,
            "handover_count": kpi["handover_pending"],
            "unanswered_count": kpi["unanswered_questions"],
            "followups": [],
            "followup_count": 0,
            "working": [],
            "working_count": 0,
            "waiting_count": 0,
        }
        try:
            from aios.db.models import PendingAction as _PA

            _pend = (
                await db.execute(
                    select(_PA)
                    .where(_PA.org_id == org_id, _PA.status == "pending")
                    .order_by(_PA.created_at.desc())
                    .limit(5)
                )
            ).scalars().all()
            _pa_agent_names: dict[str, str] = {}
            _pa_aids = {r.agent_id for r in _pend if r.agent_id}
            if _pa_aids:
                _pa_agent_names = {
                    a.id: a.name
                    for a in (
                        await db.execute(select(Agent).where(Agent.id.in_(_pa_aids)))
                    ).scalars().all()
                }
            needs_you["approvals"] = [
                {
                    "id": r.id,
                    "agent_name": _pa_agent_names.get(r.agent_id or "", "—"),
                    "tool_name": r.tool_name or "—",
                    "summary": (r.context_summary or "")[:160],
                }
                for r in _pend
            ]
            needs_you["approval_count"] = int(
                (
                    await db.execute(
                        select(func.count(_PA.id)).where(
                            _PA.org_id == org_id, _PA.status == "pending"
                        )
                    )
                ).scalar()
                or 0
            )
        except Exception:
            logger.debug("needs-you query failed", exc_info=True)

        # Inbox groups beyond approvals (OpenBot Threads pattern): follow-ups
        # due from the CRM work queue (same derivation the proactive stall
        # publisher uses) + missions still in flight.
        try:
            from aios.core import crm_service as _crm_svc
            from aios.core.home_inbox import followups_from_work_queue, mission_items

            _wq = await _crm_svc.work_queue(db, org_id, stale_days=7)
            needs_you["followups"], needs_you["followup_count"] = followups_from_work_queue(_wq)
        except Exception:
            logger.debug("followups inbox failed", exc_info=True)
        try:
            needs_you["working"] = mission_items(_missions)
            needs_you["working_count"] = int(kpi.get("mission_count") or len(needs_you["working"]))
        except Exception:
            needs_you["working"] = []
            needs_you["working_count"] = 0
        needs_you["waiting_count"] = (
            int(needs_you.get("handover_count") or 0)
            + int(needs_you.get("unanswered_count") or 0)
            + int(needs_you.get("followup_count") or 0)
        )

        # Usage rings vs plan limits: PLANS is the enforceable source, so the
        # rings show exactly what the run gate would block on.
        usage_rings = []
        try:
            import datetime as _dt_r

            from aios.config import PLANS as _PLANS
            from aios.core.home_inbox import usage_rings as _make_rings

            _plan_name = usage_monthly.get("plan") if isinstance(usage_monthly, dict) else None
            usage_rings = _make_rings(
                usage_monthly if isinstance(usage_monthly, dict) else None,
                today_iso=_dt_r.date.today().isoformat(),
                plan_limits=_PLANS.get(_plan_name or "", {}),
            )
        except Exception:
            logger.debug("usage rings failed", exc_info=True)

        if request.cookies.get(VIEW_MODE_COOKIE, "pro") == "simple":
            wa_ch = (await db.execute(
                select(ChannelConnection).where(
                    ChannelConnection.org_id == org_id,
                    ChannelConnection.channel_type.in_(["evolution", "whatsapp"]),
                    ChannelConnection.is_active == True,
                )
            )).scalars().first()
            whatsapp_connected = wa_ch is not None

            convs = (await db.execute(
                select(Conversation).where(Conversation.org_id == org_id).order_by(Conversation.created_at.desc()).limit(50)
            )).scalars().all()
            handover_pending = sum(
                1 for c in convs
                if (c.extra_data or {}).get("handover", {}).get("status") == "human"
            )

            cost_val = 0.0
            if isinstance(usage_monthly, dict):
                cost_val = float(usage_monthly.get("total_cost_all", 0.0) or 0.0)
            elif hasattr(usage_monthly, "total_cost_all"):
                cost_val = float(getattr(usage_monthly, "total_cost_all", 0.0) or 0.0)
            cost_reais = cost_val * 5.5

            unanswered = []
            for c in convs:
                unans = (c.extra_data or {}).get("unanswered_questions", [])
                for u in unans:
                    q_text = u if isinstance(u, str) else u.get("question", "")
                    if q_text:
                        unanswered.append({
                            "question": q_text,
                            "asked_at": c.created_at.strftime("%d/%m %H:%M") if c.created_at else "Hoje"
                        })

            return await _render(
                "simple_home.html",
                request,
                title="Painel da Empresa",
                stats={
                    "conversations": cc,
                    "messages": mc,
                    "total_agents": ac,
                    "active_agents": sum(1 for a in agents if a.status == "active"),
                    "handover_pending": handover_pending,
                    "cost_reais": cost_reais,
                },
                whatsapp_connected=whatsapp_connected,
                assistants=agents,
                needs_you=needs_you,
                usage_rings=usage_rings,
            )

    return await _render("dashboard.html", request, title="Dashboard",
                   stats={"agents": ac, "teams": tc, "conversations": cc, "messages": mc,
                          "active_agents": len(active_agents),
                          "active_cost": active_cost,
                          "deployed": len(active_agents),
                          "verified": sum(
                              1 for a in agents
                              if a.status == "active"
                              and deployments.get(a.id)
                              and (deployments[a.id].extra_data or {}).get("verified")
                          )},
                   teams=teams, agents=agents, usage_monthly=usage_monthly,
                   goal_progress=goal_progress, current_month=month_label,
                   kpi=kpi, needs_you=needs_you, usage_rings=usage_rings)


# ─── Analytics Dashboard ───

@router.get("/connectors", response_class=HTMLResponse)
async def connectors_page(request: Request):
    """Connectors hub (curated): status/health and entry points."""
    org_id = await _org_filter(request)
    evo_configured = bool(getattr(settings, "evolution_server_url", "") and getattr(settings, "evolution_api_key", ""))
    evo_error = None
    evo_instances_count = None
    if evo_configured:
        try:
            from aios.core.evolution_api import evo_fetch_instances

            instances = await evo_fetch_instances()
            async with db_session() as db:
                from aios.db.models import ChannelConnection

                chans = (
                    await db.execute(
                        select(ChannelConnection).where(
                            ChannelConnection.channel_type == "evolution",
                            ChannelConnection.org_id == org_id,
                        )
                    )
                ).scalars().all()
                mine = {c.config.get("instance") for c in chans if c.config}
            if not settings.internal_mode:
                instances = [i for i in instances if (i.get("name") or i.get("instanceName") or i.get("instance", {}).get("instanceName", "")) in mine]
            evo_instances_count = len(instances)
        except Exception as e:
            logger.warning("connectors: evo status check failed: %s", e)
            evo_error = "Não foi possível verificar status agora (gateway indisponível)."
    else:
        evo_error = "Servidor/chave da Evolution não configurados no ambiente."
    return await _render(
        "connectors.html",
        request,
        title="Conectores",
        evo_configured=evo_configured,
        evo_error=evo_error,
        evo_instances_count=evo_instances_count,
    )


@router.get("/sidebar/chats")
async def sidebar_chats(request: Request):
    """Recent conversations for the chat-first sidebar (JSON, polled by base.html)."""
    org_id = await _org_filter(request)
    from aios.db.models import Message as _Message
    from aios.db.models import PendingAction as _PA

    async with db_session() as db:
        convs = (
            await db.execute(
                select(Conversation)
                .where(Conversation.org_id == org_id)
                .order_by(Conversation.updated_at.desc())
                .limit(8)
            )
        ).scalars().all()
        agent_names: dict[str, str] = {}
        aids = {c.agent_id for c in convs if c.agent_id}
        if aids:
            agent_names = {
                a.id: a.name
                for a in (
                    await db.execute(select(Agent).where(Agent.id.in_(aids)))
                ).scalars().all()
            }
        pend_conv_ids: set[str] = set()
        if convs:
            pend_conv_ids = set(
                (
                    await db.execute(
                        select(_PA.conversation_id).where(
                            _PA.org_id == org_id,
                            _PA.status == "pending",
                            _PA.conversation_id.in_({c.id for c in convs}),
                        )
                    )
                ).scalars().all()
            )
        pending_total = int(
            (
                await db.execute(
                    select(func.count(_PA.id)).where(
                        _PA.org_id == org_id, _PA.status == "pending"
                    )
                )
            ).scalar()
            or 0
        )
        chats = []
        for c in convs:
            extra = c.extra_data or {}
            last = (
                await db.execute(
                    select(_Message)
                    .where(_Message.conversation_id == c.id)
                    .order_by(_Message.created_at.desc())
                    .limit(1)
                )
            ).scalars().first()
            chats.append(
                {
                    "id": c.id,
                    "agent_name": agent_names.get(c.agent_id or "") or (c.channel or "web").title(),
                    "contact": c.external_id or "",
                    "channel": c.channel or "web",
                    "preview": (last.content or "")[:80] if last else "",
                    "needs_you": bool(
                        (extra.get("handover") or {}).get("status") == "human"
                        or extra.get("unanswered_questions")
                        or c.id in pend_conv_ids
                    ),
                    "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                }
            )
        # Sidebar agent switcher (OpenBot pattern, adapted): active agents
        # with a needs-you dot when any of their conversations waits on a
        # human. Clicking an agent opens its filtered inbox.
        agents_rows = (
            await db.execute(
                select(Agent)
                .where(Agent.org_id == org_id, Agent.status == "active")
                .order_by(Agent.name)
            )
        ).scalars().all()
        agent_needs: set[str] = set()
        if agents_rows:
            for _aid, _extra in (
                await db.execute(
                    select(Conversation.agent_id, Conversation.extra_data).where(
                        Conversation.org_id == org_id,
                        Conversation.agent_id.in_([a.id for a in agents_rows]),
                    )
                )
            ).all():
                _ex = _extra or {}
                if (_ex.get("handover") or {}).get("status") == "human" or _ex.get("unanswered_questions"):
                    agent_needs.add(_aid)
        agents = [
            {"id": a.id, "name": a.name, "needs_you": a.id in agent_needs} for a in agents_rows
        ]
    return JSONResponse({"chats": chats, "pending_approvals": pending_total, "agents": agents})


@router.get("/search")
async def global_search(request: Request, q: str = ""):
    """Ctrl+K global search across agents, conversations, deals and files."""
    q = (q or "").strip()
    if len(q) < 2:
        return JSONResponse({"results": []})
    org_id = await _org_filter(request)
    from aios.db.models import Artifact, CrmDeal, Message as _Message

    like = f"%{q}%"
    results: list[dict] = []
    async with db_session() as db:
        agents = (
            await db.execute(
                select(Agent)
                .where(Agent.org_id == org_id, Agent.name.ilike(like))
                .limit(5)
            )
        ).scalars().all()
        for a in agents:
            results.append(
                {"group": "Agentes", "title": a.name, "url": f"/dashboard/agents/{a.id}/edit"}
            )
        msg_conv_ids = (
            await db.execute(
                select(_Message.conversation_id)
                .where(_Message.org_id == org_id, _Message.content.ilike(like))
                .limit(20)
            )
        ).scalars().all()
        convs = (
            await db.execute(
                select(Conversation)
                .where(
                    Conversation.org_id == org_id,
                    Conversation.id.in_(list(dict.fromkeys(msg_conv_ids))),
                )
                .limit(5)
            )
        ).scalars().all() if msg_conv_ids else []
        seen_conv = {c.id for c in convs}
        if len(convs) < 5:
            extra_convs = (
                await db.execute(
                    select(Conversation)
                    .where(
                        Conversation.org_id == org_id,
                        Conversation.external_id.ilike(like),
                    )
                    .limit(5)
                )
            ).scalars().all()
            convs = list(convs) + [c for c in extra_convs if c.id not in seen_conv]
        for c in convs[:5]:
            results.append(
                {
                    "group": "Conversas",
                    "title": c.external_id or f"Conversa {c.channel or 'web'}",
                    "url": f"/dashboard/conversations/{c.id}",
                }
            )
        deals = (
            await db.execute(
                select(CrmDeal)
                .where(
                    CrmDeal.org_id == org_id,
                    CrmDeal.lead_name.ilike(like) | CrmDeal.lead_email.ilike(like),
                )
                .limit(5)
            )
        ).scalars().all()
        for d in deals:
            results.append(
                {
                    "group": "CRM",
                    "title": d.lead_name or d.lead_email or "Negócio",
                    "url": "/dashboard/crm",
                }
            )
        files = (
            await db.execute(
                select(Artifact)
                .where(Artifact.org_id == org_id, Artifact.filename.ilike(like))
                .limit(5)
            )
        ).scalars().all()
        for f in files:
            results.append(
                {"group": "Arquivos", "title": f.filename, "url": f"/dashboard/files/{f.id}/view"}
            )
    return JSONResponse({"results": results})


@router.get("/marketplace", response_class=HTMLResponse)
async def marketplace_page(request: Request):
    """Marketplace over assets that already exist: team presets, skills, connectors."""
    org_id = await _org_filter(request)
    from aios.core.team_presets import TEAM_PRESETS
    from aios.db.models import Skill as _Skill

    async with db_session() as db:
        skills = (
            await db.execute(
                select(_Skill)
                .where(_Skill.org_id == org_id)
                .order_by(_Skill.usage_count.desc(), _Skill.name)
                .limit(60)
            )
        ).scalars().all()
    connectors = [
        {
            "name": "WhatsApp (Evolution)",
            "desc": "Atendimento no WhatsApp da empresa, com aprovação humana nos fluxos de envio.",
            "url": "/dashboard/whatsapp",
            "cta": "Conectar",
        },
        {
            "name": "Canais Slack, Telegram e e-mail",
            "desc": "Roteie conversas de Slack, Telegram ou e-mail para agentes e equipes.",
            "url": "/dashboard/channels",
            "cta": "Gerenciar canais",
        },
        {
            "name": "Importar contatos/leads (CRM)",
            "desc": "Importe CSV/JSON com prévia, mapeamento e dedupe antes de gravar.",
            "url": "/dashboard/crm/import",
            "cta": "Importar",
        },
        {
            "name": "Conhecimento e arquivos",
            "desc": "Base de conhecimento e arquivos que os agentes consultam nas conversas.",
            "url": "/dashboard/files",
            "cta": "Ver arquivos",
        },
    ]
    return await _render(
        "marketplace.html",
        request,
        title="Marketplace",
        presets=TEAM_PRESETS,
        skills=skills,
        connectors=connectors,
    )


@router.get("/analytics", response_class=HTMLResponse)
async def analytics_page(request: Request):
    """Analytics & Telemetry dashboard."""
    return await _render("analytics.html", request, title="Análises")

@router.get("/crm/import", response_class=HTMLResponse)
async def crm_import_page(request: Request):
    return await _render("crm_import.html", request, title="Importar CRM")


@router.post("/crm/import/preview", response_class=HTMLResponse)
async def crm_import_preview(request: Request):
    org_id = await _org_filter(request)
    form = await request.form()
    file = ffile(form, "file")
    dedupe_key = fstr(form, "dedupe_key") or "lead_email"
    apply_mode = fstr(form, "apply_mode") or "upsert"
    pipeline = fstr(form, "pipeline") or "default"
    mapping_json = fstr(form, "mapping_json") or ""

    if not file:
        return await _render("crm_import.html", request, title="Importar CRM", error="Arquivo é obrigatório.")

    try:
        raw_bytes = await file.read()
        filename = file.filename or ""
        name = filename.lower()
        if name.endswith(".json"):
            data = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
            if isinstance(data, list):
                rows_raw = [r for r in data if isinstance(r, dict)]
            elif isinstance(data, dict):
                for k in ("deals", "items", "rows", "data"):
                    if isinstance(data.get(k), list):
                        rows_raw = [r for r in data[k] if isinstance(r, dict)]
                        break
                else:
                    rows_raw = [data]
            else:
                rows_raw = []
        else:
            import csv
            import io
            text = raw_bytes.decode("utf-8-sig", errors="ignore")
            reader = csv.DictReader(io.StringIO(text))
            rows_raw = [dict(r) for r in reader]
    except Exception as e:
        return await _render("crm_import.html", request, title="Importar CRM", error=f"Falha ao ler arquivo: {e}")

    mapping: dict[str, str] = {}
    if mapping_json.strip():
        try:
            mapping = json.loads(mapping_json)
            if not isinstance(mapping, dict):
                mapping = {}
        except Exception:
            mapping = {}
    if not mapping and rows_raw:
        sample = rows_raw[0]
        for c in list(sample.keys()):
            lc = c.lower().strip()
            if lc in ("nome", "name", "lead_name", "nome do lead"):
                mapping[c] = "lead_name"
            elif lc in ("email", "e-mail", "lead_email", "mail"):
                mapping[c] = "lead_email"
            elif lc in ("telefone", "phone", "lead_phone", "tel", "celular"):
                mapping[c] = "lead_phone"
            elif lc in ("valor", "value", "amount"):
                mapping[c] = "value"
            elif lc in ("stage", "etapa"):
                mapping[c] = "stage"
            elif lc in ("source", "origem"):
                mapping[c] = "source"
            elif lc in ("score",):
                mapping[c] = "score"

    def map_row(raw: dict) -> dict:
        out = {"lead_name": "", "lead_email": "", "lead_phone": "", "value": 0.0, "stage": "prospection", "source": "import", "score": 0}
        for src, dst in (mapping or {}).items():
            if dst not in out:
                continue
            val = raw.get(src)
            if val is None:
                continue
            sval = str(val).strip()
            if dst == "value":
                try:
                    out["value"] = float(str(sval).replace(",", "."))
                except Exception:
                    out["value"] = 0.0
            elif dst == "score":
                try:
                    out["score"] = int(float(str(sval).replace(",", ".")))
                except Exception:
                    out["score"] = 0
            else:
                out[dst] = sval
        return out

    mapped = [map_row(r) for r in rows_raw]
    valid = [m for m in mapped if (m.get("lead_name") or m.get("lead_email") or m.get("lead_phone"))]
    total_rows = len(rows_raw)
    valid_rows = len(valid)

    matched_count = 0
    new_count = 0
    if dedupe_key in ("lead_email", "lead_phone") and valid:
        keys = [str(v.get(dedupe_key) or "").strip() for v in valid if str(v.get(dedupe_key) or "").strip()]
        if keys:
            async with db_session() as db:
                from aios.db.models import CrmDeal
                if dedupe_key == "lead_email":
                    existing = (await db.execute(select(CrmDeal.id).where(CrmDeal.org_id == org_id, CrmDeal.lead_email.in_(keys)))).scalars().all()
                else:
                    existing = (await db.execute(select(CrmDeal.id).where(CrmDeal.org_id == org_id, CrmDeal.lead_phone.in_(keys)))).scalars().all()
                matched_count = len(set(existing))
        new_count = max(valid_rows - matched_count, 0)
    else:
        new_count = valid_rows

    sample_headers = ["lead_name", "lead_email", "lead_phone", "value", "stage", "source", "score"]
    sample_rows = [{h: m.get(h, "") for h in sample_headers} for m in valid[:20]]
    rows_json = json.dumps(valid, ensure_ascii=False)

    return await _render(
        "crm_import_preview.html",
        request,
        title="Prévia importação CRM",
        total_rows=total_rows,
        valid_rows=valid_rows,
        dedupe_key=dedupe_key,
        apply_mode=apply_mode,
        pipeline=pipeline,
        matched_count=matched_count,
        new_count=new_count,
        sample_headers=sample_headers,
        sample_rows=sample_rows,
        rows_json=rows_json,
    )


@router.post("/crm/import/apply-request", response_class=HTMLResponse)
async def crm_import_apply_request(request: Request):
    from aios.api.deps import get_dashboard_user
    org_id = await _org_filter(request)
    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard/login", status_code=303)
    form = await request.form()
    dedupe_key = fstr(form, "dedupe_key") or "lead_email"
    apply_mode = fstr(form, "apply_mode") or "upsert"
    pipeline = fstr(form, "pipeline") or "default"
    rows_json = fstr(form, "rows_json") or "[]"
    try:
        rows = json.loads(rows_json)
        if not isinstance(rows, list):
            rows = []
    except Exception:
        rows = []
    valid_rows = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        if not (str(r.get("lead_name") or "").strip() or str(r.get("lead_email") or "").strip() or str(r.get("lead_phone") or "").strip()):
            continue
        valid_rows.append({
            "lead_name": str(r.get("lead_name") or "").strip(),
            "lead_email": str(r.get("lead_email") or "").strip(),
            "lead_phone": str(r.get("lead_phone") or "").strip(),
            "value": float(r.get("value") or 0),
            "stage": str(r.get("stage") or "prospection").strip() or "prospection",
            "source": "import",
            "score": int(r.get("score") or 0),
        })
    if not valid_rows:
        return RedirectResponse("/dashboard/crm/import", status_code=303)
    from aios.db.models import PendingAction
    from aios.core.audit import log_audit
    async with db_session() as db:
        pa = PendingAction(
            org_id=org_id,
            agent_id="",
            conversation_id="",
            tool_name="crm_import_apply",
            tool_args={
                "dedupe_key": dedupe_key if dedupe_key in ("lead_email", "lead_phone", "none") else "lead_email",
                "apply_mode": apply_mode if apply_mode in ("upsert", "create_only") else "upsert",
                "pipeline": pipeline[:50] if pipeline else "default",
                "rows": valid_rows,
                "rows_count": len(valid_rows),
                "_draft_source": "dashboard_crm_import",
            },
            context_summary=f"Import CRM: {len(valid_rows)} linhas (dedupe={dedupe_key}, modo={apply_mode}, pipeline={pipeline}). Requer aprovação antes de gravar.",
            status="pending",
        )
        db.add(pa)
        await db.flush()
        await log_audit(db, org_id, "crm.import.requested", "pending_action", user_id=user.id, resource_id=pa.id, details={"rows_count": len(valid_rows), "dedupe_key": dedupe_key, "apply_mode": apply_mode})
        await db.commit()
    return RedirectResponse("/dashboard/approvals?status=pending", status_code=303)



@router.get("/autoscale", response_class=HTMLResponse)
async def autoscale_page(request: Request):
    """Autoscale status por org — expõe check_autoscale + custo por workflow."""
    org_id = await _org_filter(request)
    from aios.core.autoscaling import check_autoscale
    result = await check_autoscale(org_id)
    async with db_session() as db:
        from sqlalchemy import select
        from aios.db.models import AgentMetric, WorkflowRun
        rows = (await db.execute(select(AgentMetric).where(AgentMetric.org_id == org_id).order_by(AgentMetric.hour.desc()).limit(5))).scalars().all()
        history = [{"hour": r.hour, "messages": r.messages, "avg_ms": r.avg_response_ms, "errors": r.errors} for r in rows]
        runs = (await db.execute(select(WorkflowRun).where(WorkflowRun.org_id == org_id).order_by(WorkflowRun.created_at.desc()).limit(5))).scalars().all()
        wf_history = [{"id": r.id[:8], "status": r.status, "tokens": r.tokens, "cost": r.cost_usd, "nodes": len(r.node_status or {})} for r in runs]
    return await _render("autoscale.html", request, title="Autoscale", autoscale=result, history=history, wf_history=wf_history)


@router.get("/control-center", response_class=HTMLResponse)
async def control_center(request: Request):
    """Deal Desk Governado — HITL + degradação + financeiro + humano desvios. Wedge Control Center."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        from sqlalchemy import select, desc
        from aios.db.models import AgentMetric, AuditLog, CrmDeal, CrmDealVersion, PendingAction
        # HITL queue
        pending = (await db.execute(select(PendingAction).where(PendingAction.org_id == org_id, PendingAction.status == "pending").order_by(desc(PendingAction.created_at)).limit(20))).scalars().all()
        # metrics 7d
        metrics = (await db.execute(select(AgentMetric).where(AgentMetric.org_id == org_id).order_by(desc(AgentMetric.hour)).limit(24))).scalars().all()
        # deals com versionamento recente (human deviation)
        versions = (await db.execute(select(CrmDealVersion).where(CrmDealVersion.org_id == org_id).order_by(desc(CrmDealVersion.created_at)).limit(20))).scalars().all()
        # deals totais
        deals = (await db.execute(select(CrmDeal).where(CrmDeal.org_id == org_id).order_by(desc(CrmDeal.updated_at)).limit(10))).scalars().all()
        # audit últimos
        logs = (await db.execute(select(AuditLog).where(AuditLog.org_id == org_id).order_by(desc(AuditLog.created_at)).limit(20))).scalars().all()
        # degradação simples: avg errors últimos 24h vs anterior
        hist = [{"hour": m.hour, "errors": m.errors, "avg_ms": m.avg_response_ms, "messages": m.messages} for m in metrics]
        pending_data = [{"id": p.id[:8], "tool": p.tool_name, "summary": p.context_summary[:120], "status": p.status} for p in pending]
        deals_data = [{"id": d.id[:8], "name": d.lead_name, "stage": d.stage, "value": d.value} for d in deals]
    return await _render("control_center.html", request, title="Control Center — Deal Desk Governado", pending=pending_data, metrics=hist, versions=versions, deals=deals_data, logs=logs)


# ─── Approvals (human-in-the-loop queue) ───

@router.get("/approvals", response_class=HTMLResponse)
async def approvals_page(request: Request, status: str = "pending"):
    """The queue the API already exposed, until now only reachable by curl."""
    org_id = await _org_filter(request)
    from sqlalchemy import desc
    from aios.db.models import Agent as _Agent, Conversation as _Conversation, PendingAction

    async with db_session() as db:
        rows = (
            await db.execute(
                select(PendingAction)
                .where(PendingAction.org_id == org_id, PendingAction.status == status)
                .order_by(desc(PendingAction.created_at))
                .limit(100)
            )
        ).scalars().all()
        agent_ids = {r.agent_id for r in rows}
        conv_ids = {r.conversation_id for r in rows}
        agent_names = {
            a.id: a.name
            for a in (
                await db.execute(select(_Agent).where(_Agent.id.in_(agent_ids)))
            ).scalars().all()
        } if agent_ids else {}
        conversations = {
            c.id: c.external_id
            for c in (
                await db.execute(select(_Conversation).where(_Conversation.id.in_(conv_ids)))
            ).scalars().all()
        } if conv_ids else {}

    actions = [
        {
            "id": r.id,
            "agent": agent_names.get(r.agent_id, r.agent_id[:8]),
            "contact": conversations.get(r.conversation_id) or "—",
            "tool_name": r.tool_name,
            "tool_args": r.tool_args,
            "context_summary": r.context_summary,
            "status": r.status,
            "created_at": r.created_at,
            "decided_by": r.decided_by,
            "decided_at": r.decided_at,
            "evidence": r.evidence or {},
            "budget_impact": r.budget_impact,
        }
        for r in rows
    ]
    return await _render(
        "approvals.html", request, title="Aprovações", actions=actions, status=status
    )


async def _dashboard_decision(request: Request, action_id: str, *, approve: bool, source: str) -> RedirectResponse:
    """Dashboard HITL decision — same authority gate as /api/approvals.

    Reuses the API approval authority loader instead of calling the manager
    raw, so member-role and self-approval denials cannot be bypassed via the
    dashboard HTML path.
    """
    from aios.api.approvals import _load_approval_or_404
    from aios.core.approval import approval_manager
    from aios.core.audit import log_audit

    user_id = getattr(request.state, "user_id", "") or ""
    org_id = await _org_filter(request)
    async with db_session() as db:
        user = await db.get(User, user_id) if user_id else None
        if not user:
            return RedirectResponse("/dashboard/approvals", status_code=303)
        try:
            row = await _load_approval_or_404(db, action_id=action_id, org_id=org_id, user=user, source=source)
        except HTTPException:
            return RedirectResponse("/dashboard/approvals", status_code=303)
        if approve:
            ok = await approval_manager.approve(action_id, decided_by=user.id, org_id=org_id)
            if ok:
                try:
                    await log_audit(db, user.org_id, "approval.approved", "pending_action",
                                    user_id=user.id, resource_id=action_id,
                                    details={"tool_name": row.tool_name, "via": "dashboard"})
                    await db.commit()
                except Exception:
                    pass
                # post-hooks: whatsapp draft send
                try:
                    from sqlalchemy import select
                    from aios.db.models import PendingAction as DBAction
                    fresh = (
                        await db.execute(
                            select(DBAction).where(DBAction.id == action_id).execution_options(populate_existing=True)
                        )
                    ).scalar_one_or_none()
                    if fresh and str(fresh.tool_name or "") == "whatsapp_send_draft":
                        from aios.core.whatsapp.service import send_via_gateway
                        ta = fresh.tool_args if isinstance(fresh.tool_args, dict) else {}
                        inst = str(ta.get("instance") or "")
                        to = str(ta.get("to") or "")
                        text = str(ta.get("text") or "")
                        prov = str(ta.get("provider") or "baileys")
                        if inst and to:
                            res = await send_via_gateway(inst, to, text, prov)
                            await log_audit(db, user.org_id, "whatsapp.draft.sent" if res.get("ok") else "whatsapp.draft.send_failed", "pending_action",
                                            user_id=user.id, resource_id=action_id,
                                            details={"ok": bool(res.get("ok")), "to": to, "instance": inst})
                            await db.commit()
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("dashboard whatsapp draft posthook failed")

                # post-hooks: crm_import_apply
                try:
                    from sqlalchemy import select
                    from aios.db.models import PendingAction as DBAction, CrmDeal
                    fresh = (
                        await db.execute(
                            select(DBAction).where(DBAction.id == action_id).execution_options(populate_existing=True)
                        )
                    ).scalar_one_or_none()
                    if fresh and str(fresh.tool_name or "") == "crm_import_apply":
                        ta = fresh.tool_args if isinstance(fresh.tool_args, dict) else {}
                        rows = ta.get("rows") if isinstance(ta.get("rows"), list) else []
                        dedupe_key = str(ta.get("dedupe_key") or "lead_email")
                        apply_mode = str(ta.get("apply_mode") or "upsert")
                        pipeline = str(ta.get("pipeline") or "default")[:50]
                        created = 0
                        updated = 0
                        skipped = 0
                        for rrow in rows:
                            if not isinstance(rrow, dict):
                                skipped += 1
                                continue
                            name = str(rrow.get("lead_name") or "").strip()
                            email = str(rrow.get("lead_email") or "").strip()
                            phone = str(rrow.get("lead_phone") or "").strip()
                            if not (name or email or phone):
                                skipped += 1
                                continue
                            deal = None
                            if apply_mode == "upsert" and dedupe_key != "none":
                                if dedupe_key == "lead_email" and email:
                                    deal = (await db.execute(select(CrmDeal).where(CrmDeal.org_id == user.org_id, CrmDeal.lead_email == email))).scalar_one_or_none()
                                elif dedupe_key == "lead_phone" and phone:
                                    deal = (await db.execute(select(CrmDeal).where(CrmDeal.org_id == user.org_id, CrmDeal.lead_phone == phone))).scalar_one_or_none()
                            if deal is None:
                                deal = CrmDeal(
                                    org_id=user.org_id,
                                    lead_name=name,
                                    lead_email=email,
                                    lead_phone=phone,
                                    value=float(rrow.get("value") or 0),
                                    stage=str(rrow.get("stage") or "prospection") or "prospection",
                                    source="import",
                                    score=int(rrow.get("score") or 0),
                                    pipeline=pipeline,
                                )
                                db.add(deal)
                                created += 1
                            else:
                                if apply_mode == "create_only":
                                    skipped += 1
                                    continue
                                deal.lead_name = name or deal.lead_name
                                if email:
                                    deal.lead_email = email
                                if phone:
                                    deal.lead_phone = phone
                                try:
                                    deal.value = float(rrow.get("value") or 0)
                                except Exception:
                                    pass
                                if rrow.get("stage"):
                                    deal.stage = str(rrow.get("stage") or deal.stage)
                                try:
                                    deal.score = int(rrow.get("score") or 0)
                                except Exception:
                                    pass
                                deal.pipeline = pipeline or deal.pipeline
                                updated += 1
                        try:
                            await db.commit()
                        except Exception:
                            logger.exception("dashboard crm_import_apply failed")
                            await db.rollback()
                        else:
                            await log_audit(db, user.org_id, "crm.import.applied", "pending_action",
                                            user_id=user.id, resource_id=action_id,
                                            details={"created": created, "updated": updated, "skipped": skipped, "via": "dashboard"})
                            await db.commit()
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("dashboard crm_import_apply posthook failed")
        else:
            await approval_manager.reject(action_id, decided_by=user.id, org_id=org_id)
            try:
                await log_audit(db, user.org_id, "approval.rejected", "pending_action",
                                user_id=user.id, resource_id=action_id,
                                details={"tool_name": row.tool_name, "via": "dashboard"})
                await db.commit()
            except Exception:
                pass
    return RedirectResponse("/dashboard/approvals", status_code=303)


@router.post("/approvals/{action_id}/approve", response_class=HTMLResponse)
async def approvals_approve(request: Request, action_id: str):
    return await _dashboard_decision(request, action_id, approve=True, source="dashboard.approvals.approve")


@router.post("/approvals/{action_id}/reject", response_class=HTMLResponse)
async def approvals_reject(request: Request, action_id: str):
    return await _dashboard_decision(request, action_id, approve=False, source="dashboard.approvals.reject")


@router.get("/security/preapprovals", response_class=HTMLResponse)
async def security_preapprovals_page(request: Request):
    """Read-only view of stored preapproval policy. No approval decisions here."""
    from aios.api.deps import get_dashboard_user
    from aios.api.security import _preapproval_payload
    from aios.governance.security import is_founder_authority

    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard/login", status_code=303)
    async with db_session() as db:
        org = await db.get(Organization, user.org_id)
    if not is_founder_authority(user=user, org=org):
        return HTMLResponse(
            "<h1>403</h1><p>Founder/owner authority required.</p>",
            status_code=403,
        )
    extra = getattr(org, "extra_data", None) or {}
    sec = extra.get("security_policy") if isinstance(extra.get("security_policy"), dict) else {}
    return await _render(
        "security_preapprovals.html", request,
        title="Pré-aprovações armazenadas",
        **_preapproval_payload(org),
        updated_at=sec.get("updated_at"),
        updated_by=sec.get("updated_by"),
    )


# ─── Workflow contracts (ICM-X) ───

@router.get("/contracts", response_class=HTMLResponse)
async def contracts_page(request: Request):
    """Read-only view of the contracts the runtime enforces on paid workflows.

    The manifest is already validated and frozen at import time; this page is
    the buyer-facing proof: which tools an agent may and may not call, the cost
    ceiling per run, and whether a human approval is required.
    """
    org_id = await _org_filter(request)
    from aios.verticals.car_dealership_us.workflows import (
        WORKFLOW_CONTRACTS,
        has_contract,
        paid_workflow_class,
    )

    async with db_session() as db:
        org = await db.get(Organization, org_id)
        agents = (
            await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))
        ).scalars().all()

    contracts = []
    for name, manifest in WORKFLOW_CONTRACTS.items():
        contracts.append(
            {
                "id": manifest.id,
                "workflow_class": name,
                "version": manifest.version,
                "description": manifest.description,
                "timeout_seconds": manifest.timeout_seconds,
                "max_llm_calls": manifest.max_llm_calls,
                "max_cost_usd": manifest.max_cost_usd,
                "allowed_tools": manifest.allowed_tools,
                "denied_tools": manifest.denied_tools,
                "approval_required": manifest.approval_required,
                "side_effects": manifest.side_effects,
                "inputs_schema": manifest.inputs_schema,
                "outputs_schema": manifest.outputs_schema,
                "max_context_tokens": manifest.context.max_context_tokens,
                "max_attempts": manifest.retry.max_attempts,
            }
        )

    # ICM paid-workflow contracts belong to the dealership tenant (showcar).
    # Operator orgs (pixor) must not surface dealership contracts.
    if org is None or org.slug != "showcar":
        contracts = []

    governed = []
    for a in agents:
        declared = paid_workflow_class(a.extra_data)
        if not declared:
            continue
        icm = (a.extra_data or {}).get("icm") or {}
        governed.append(
            {
                "agent": a.name,
                "workflow_class": declared,
                "has_contract": has_contract(declared),
                "bound": bool(icm.get("stage_id") or icm.get("stage_manifest")),
                "workspace": icm.get("workspace_id", ""),
            }
        )

    return await _render(
        "contracts.html",
        request,
        title="Contratos de Workflow",
        contracts=contracts,
        governed=governed,
    )


# ─── Agent Canvas ───

@router.get("/agent-canvas", response_class=HTMLResponse)
async def agent_canvas(request: Request):
    """Live canvas of agents working together.

    Org is resolved strictly, unlike _org_filter(). _org_filter falls back to
    _default_org_id(), which returns the hardcoded "pixor" operator org — the
    exact default-tenant fallback that once served a tenant's agent roster and
    spend to an anonymous request. Live agent output is more sensitive than a
    roster, so this route refuses when the authenticated org is unknown rather
    than guessing.
    """
    from aios.api.deps import create_jwt_token, get_dashboard_user
    import aios.core.agent_events as agent_events

    org_id = getattr(request.state, "org_id", None)
    if not org_id:
        return HTMLResponse(
            "<h1>403</h1><p>No organization resolved for this session. "
            "Sign in again.</p>",
            status_code=403,
        )

    user = await get_dashboard_user(request)
    if not user:
        return HTMLResponse(
            "<h1>403</h1><p>Not authenticated.</p>", status_code=403
        )

    async with db_session() as db:
        agents = (
            await db.execute(
                select(Agent).where(Agent.org_id == org_id).order_by(Agent.name)
            )
        ).scalars().all()
        teams = (
            await db.execute(select(Team).where(Team.org_id == org_id))
        ).scalars().all()

    return await _render(
        "agent_canvas.html",
        request,
        title="Agent Canvas",
        agents=agents,
        teams=teams,
        ws_token=create_jwt_token(user.id, org_id),
        org_id=org_id,
        cross_process=bool(agent_events.CROSS_PROCESS),
    )


# ─── Agent CRUD ───

AGENT_TYPES = ["custom", "orchestrator", "manager", "manager_sales", "manager_dev", "manager_red", "manager_blue", "manager_data", "sdr", "lead_finder", "closer", "support", "data_analyst", "data_scientist", "deal_auditor", "pricing_guardian", "evidence_compiler", "performance_watcher", "human_auditor", "media_manager", "market_intelligence", "content_strategist", "content_producer", "personal_assistant", "car_dealership_us_lead_capture", "car_dealership_us_lead_follow_up"]
ROUTING_STRATEGIES = ["supervisor", "round_robin", "broadcast", "semantic"]


async def _set_org_agent_mode(org_id: str, mode: str) -> None:
    async with db_session() as db:
        org = await db.get(Organization, org_id)
        if org:
            org.extra_data = {**(org.extra_data or {}), "agent_mode": mode}
            await db.commit()


@router.post("/agents/mode")
async def agent_mode_set(request: Request, mode: str = Form(...)):
    """Flip the org's active agent setup. Both-bound channels/conversations
    dispatch by this mode on every entrypoint (see core.dispatch.org_agent_mode).
    Multi lands on the teams page; single lands back on the agents list."""
    org_id = await _resolve_org_id(request)
    if mode not in ("single", "multi"):
        return RedirectResponse("/dashboard/agents", status_code=303)
    await _set_org_agent_mode(org_id, mode)
    target = "/dashboard/agents/teams" if mode == "multi" else "/dashboard/agents"
    return RedirectResponse(target, status_code=303)


@router.get("/agents/mode")
async def agent_mode_bare(request: Request):
    """Refresh/back-button landing after a toggle submit: go to the list
    instead of a bare 404 JSON. ?mode= also flips the setup (link form)."""
    mode = (request.query_params.get("mode") or "").strip()
    if mode in ("single", "multi"):
        await _set_org_agent_mode(await _resolve_org_id(request), mode)
        target = "/dashboard/agents/teams" if mode == "multi" else "/dashboard/agents"
        return RedirectResponse(target, status_code=303)
    return RedirectResponse("/dashboard/agents", status_code=303)


@router.get("/agents", response_class=HTMLResponse)
async def agent_list(request: Request):
    org_id = await _org_filter(request)
    async with db_session() as db:
        _org = await db.get(Organization, org_id)
        agent_mode = ((_org.extra_data or {}).get("agent_mode") if _org else None) or "single"
        _set_mode = (request.query_params.get("set_mode") or "").strip()
        if _set_mode in ("single", "multi") and _org:
            _org.extra_data = {**(_org.extra_data or {}), "agent_mode": _set_mode}
            await db.commit()
            agent_mode = _set_mode
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.created_at.desc()))).scalars().all()
        teams_map: dict[str, list[str]] = {}
        result = await db.execute(
            select(Team).options(selectinload(Team.agents)).where(Team.org_id == org_id)
        )
        for t in result.scalars():
            for a in (t.agents or []):
                teams_map.setdefault(a.id, []).append(t.name)
        # Mode badges on the list: channels bound directly to each agent
        # (team membership comes from teams_map above).
        direct_channel_counts: dict[str, int] = {}
        for _aid, _cnt in (await db.execute(
            select(ChannelConnection.agent_id, func.count(ChannelConnection.id))
            .where(ChannelConnection.org_id == org_id, ChannelConnection.agent_id.is_not(None))
            .group_by(ChannelConnection.agent_id)
        )).all():
            direct_channel_counts[str(_aid)] = int(_cnt)
        from aios.core.deployment import latest_instances, system_status

        deployments = await latest_instances(db, org_id, [a.id for a in agents])
        readiness = await system_status(await db.health())
        active_agents = [a for a in agents if a.status == "active"]
        archived_agents = [a for a in agents if a.status == "archived"]
        verified_count = sum(
            1 for a in active_agents
            if deployments.get(a.id) and (deployments[a.id].extra_data or {}).get("verified")
        )
        unverified_count = len(active_agents) - verified_count
        from aios.core.fleet_verify import get_fleet_state

        fleet_state = await get_fleet_state(org_id)

        from aios.db.models import Skill as _Skill

        skills = (await db.execute(select(_Skill).where(_Skill.org_id == org_id))).scalars().all()
        skills_count = int(len(skills))
        skill_by_id = {s.id: s for s in skills}
        skill_by_type: dict = {}
        for s in skills:
            skill_by_type.setdefault(s.skill_type, s)
        # skill.md de cada agente: ligada por skill.id == agent.id
        # (import id-preserving), skill.agent_id == agent.id, ou
        # skill.skill_type == agent.agent_type (tipo).
        skill_for_agent: dict = {}
        for a in agents:
            skill = skill_by_id.get(a.id) or skill_by_type.get(a.agent_type)
            if skill is None:
                skill = next((s for s in skills if s.agent_id == a.id), None)
            if skill is not None:
                skill_for_agent[a.id] = skill
        from aios.core.platform_settings import get_saved_knobs as _get_saved_knobs

        _runtime_saved = await _get_saved_knobs(db)
        runtime_can_operate = await _can_operate_runtime(request)
    return await _render(
        "agents.html",
        request,
        title="Agentes",
        runtime_jobs_process=settings.worker_max_jobs,
        runtime_jobs_saved=_runtime_saved.get("worker_max_jobs"),
        runtime_can_operate=runtime_can_operate,
        agents=agents,
        teams_map=teams_map,
        direct_channel_counts=direct_channel_counts,
        agent_mode=agent_mode,
        deployments=deployments,
        readiness=readiness,
        active_count=len(active_agents),
        archived_count=len(archived_agents),
        archived_agents=archived_agents,
        skills_count=skills_count,
        skill_for_agent=skill_for_agent,
        verified_count=verified_count,
        unverified_count=unverified_count,
        fleet_state=fleet_state,
        deploy_result=request.query_params.get("deploy"),
        deploy_reason=request.query_params.get("reason", ""),
    )


@router.get("/agents/new", response_class=HTMLResponse)
async def agent_new_form(request: Request, type: str | None = None, template: str | None = None):
    from types import SimpleNamespace
    org_id = await _org_filter(request)
    tname = type or template
    preset_agent = None
    if tname:
        from aios.templates import apply_template

        tmpl = apply_template(tname) if tname in TEMPLATES else None
        if tmpl:
            name_map = {
                "deal_auditor": "Deal Auditor",
                "pricing_guardian": "Pricing Guardian",
                "evidence_compiler": "Evidence Compiler",
                "performance_watcher": "Performance Watcher",
                "human_auditor": "Human Auditor Assistant",
                "lead_finder": "Prospector de Leads",
            }
            preset_name = name_map.get(tname, tname.replace("_", " ").title())
            preset_agent = SimpleNamespace(
                id="",
                name=preset_name,
                agent_type=tname,
                system_prompt=tmpl.get("system_prompt", ""),
                llm_config=tmpl.get("llm_config", {}),
                tools=tmpl.get("tools", []),
                memory_config=tmpl.get("memory_config", {}),
                governance_config=tmpl.get("governance_config", {}),
                status="draft",
            )
    async with db_session() as db:
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
    return await _render("agent_form.html", request, title="Novo Agente",
                   agent=preset_agent, agent_types=AGENT_TYPES, agents=agents,
                   tier_ladder=TIER_LADDER)


@router.get("/agents/{aid}/edit", response_class=HTMLResponse)
async def agent_edit_form(request: Request, aid: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        # org check: the form renders system_prompt/tools/llm_config, so without
        # this another org's agent definition would be editable and readable.
        if not agent or agent.org_id != org_id:
            return RedirectResponse("/dashboard/agents", status_code=303)
        from aios.core.deployment import deployment_view

        history = (
            await db.execute(
                select(AgentInstance)
                .where(AgentInstance.agent_id == aid, AgentInstance.org_id == org_id)
                .order_by(AgentInstance.created_at.desc())
                .limit(5)
            )
        ).scalars().all()
        deployment = deployment_view(agent, latest=history[0] if history else None, history=history)
        # Mode shortcut card: where this agent is bound (direct channel vs team
        # member). The single/team switch itself stays per-channel.
        bound_channels = (await db.execute(
            select(ChannelConnection)
            .where(ChannelConnection.org_id == org_id, ChannelConnection.agent_id == aid)
            .order_by(ChannelConnection.label.asc())
        )).scalars().all()
        agent_teams = (await db.execute(
            select(Team)
            .where(Team.org_id == org_id,
                   Team.id.in_(select(team_agents.c.team_id).where(team_agents.c.agent_id == aid)))
            .order_by(Team.name.asc())
        )).scalars().all()
    return await _render("agent_form.html", request, title="Editar Agente",
                   agent=agent, agent_types=AGENT_TYPES, agents=agents,
                   tier_ladder=TIER_LADDER, deployment=deployment,
                   bound_channels=bound_channels, agent_teams=agent_teams)


@router.get("/agents/{aid}/versions", response_class=HTMLResponse)
async def agent_versions_page(request: Request, aid: str):
    """S2 versionamento — lista versões com Diff + Rollback 1-click (sem recriar tabela)."""
    import json as _json
    org_id = await _org_filter(request)
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        if not agent or agent.org_id != org_id:
            return HTMLResponse("<h2>Agente não encontrado</h2><a href='/dashboard/agents'>Voltar</a>", status_code=404)
        from aios.db.models import AgentVersion
        vers = (await db.execute(select(AgentVersion).where(AgentVersion.agent_id == aid).order_by(AgentVersion.version.desc()).limit(50))).scalars().all()
        # json para JS diff fallback
        versions_json = _json.dumps([{"id": v.id, "version": v.version} for v in vers])
    return await _render("versions.html", request, title=f"Versões — {agent.name}", agent=agent, versions=vers, versions_json=versions_json)


@router.get("/agents/{aid}/skill", response_class=HTMLResponse)
async def agent_skill_page(request: Request, aid: str):
    """skill.md de um agente: ligada por skill.id == agent.id,
    skill.agent_id == agent.id ou skill.skill_type == agent.agent_type.
    Sem agente, aid pode ser o id de uma skill standalone (edição direta)."""
    org_id = await _org_filter(request)
    from aios.db.models import Skill as _Skill
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        skill = None
        if agent is not None and agent.org_id == org_id:
            skills = (await db.execute(select(_Skill).where(_Skill.org_id == org_id))).scalars().all()
            skill = next((s for s in skills if s.id == aid or s.agent_id == aid), None)
            if skill is None:
                skill = next((s for s in skills if s.skill_type == agent.agent_type), None)
        elif agent is None:
            skill = await db.get(_Skill, aid)
            if skill is not None and skill.org_id != org_id:
                skill = None
        if not skill:
            if agent is None:
                return HTMLResponse("<h2>Agente não encontrado</h2><a href='/dashboard/agents'>Voltar</a>", status_code=404)
            return HTMLResponse("<h2>skill.md não encontrado para este agente</h2><a href='/dashboard/agents'>Voltar</a>", status_code=404)
    return await _render("agent_skill.html", request, title=f"skill.md — {skill.name}", agent=agent, skill=skill)


@router.get("/skills", response_class=HTMLResponse)
async def skills_page(request: Request):
    """List of skills for the current org; skills bound to an agent link to its skill.md page."""
    org_id = await _org_filter(request)
    from aios.db.models import Skill as _Skill

    async with db_session() as db:
        skills = (await db.execute(select(_Skill).where(_Skill.org_id == org_id))).scalars().all()
    return await _render("skills.html", request, title="Habilidades", skills=skills)


@router.get("/agents/{aid}/clone")
async def agent_clone(request: Request, aid: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        src = await db.get(Agent, aid)
        if not src or src.org_id != org_id:
            return RedirectResponse("/dashboard/agents", status_code=303)
        clone_name = f"{src.name} (copy)"
        _copy_n = 2
        while await _agent_name_taken(db, org_id, clone_name):
            clone_name = f"{src.name} (copy {_copy_n})"
            _copy_n += 1
        agent = Agent(
            org_id=src.org_id, name=clone_name,
            agent_type=src.agent_type, system_prompt=src.system_prompt,
            llm_config=dict(src.llm_config) if src.llm_config else {},
            tools=list(src.tools) if src.tools else [],
            memory_config=dict(src.memory_config) if src.memory_config else {},
        )
        db.add(agent)
        await db.flush()
        from aios.db.models import AgentVersion as _AV2
        db.add(_AV2(agent_id=agent.id, org_id=agent.org_id, version=1, name=agent.name, system_prompt=agent.system_prompt, llm_config=dict(agent.llm_config or {}), tools=list(agent.tools or []), memory_config=dict(agent.memory_config or {}), governance_config=dict(agent.governance_config or {}), agent_type=agent.agent_type, change_note="clone"))
        await db.commit()
    return RedirectResponse("/dashboard/agents", status_code=303)


@router.post("/agents/save")
async def agent_save(
    request: Request,
    agent_id: str = Form(""),
    name: str = Form(...),
    agent_type: str = Form("custom"),
    system_prompt: str = Form(""),
    model: str = Form(""),  # empty/absent = no assignment (archived/draft may be modelless)
    temperature: float = Form(0.7),
    max_tokens: int = Form(4096),
    min_tier: str = Form(""),
    max_tier: str = Form(""),
    tools: str = Form(""),
    short_term_buffer: int = Form(50),
    long_term_enabled: bool = Form(False),
    episodic_enabled: bool = Form(False),
    autonomous: str = Form(None),
    autonomy_level: int = Form(1),
    autonomy_financial_limit_brl: float = Form(0),
    max_trials: int = Form(3),
    hitl_threshold: int = Form(5000),
    hitl_discount_threshold: int = Form(10),
    mode: str = Form("advanced"),
    solution_key: str = Form("whatsapp_atendente"),
    business_name: str = Form(""),
    business_description: str = Form(""),
    intelligence_level: str = Form("fast"),
    tone: str = Form("amigavel"),
    business_hours: str = Form(""),
    off_hours_behavior: str = Form("take_note"),
    faq_text: str = Form(""),
):
    # Simple Mode: compile via plug-and-play compiler
    extra_data: dict = {}
    if mode == "simple":
        from aios.core.simple_compiler import compile_plug_and_play_agent
        form_data = await request.form()
        rules_list = list(form_data.getlist("rules")) if hasattr(form_data, "getlist") else []
        compiled = compile_plug_and_play_agent(
            solution_key=solution_key,
            name=name,
            business_name=business_name,
            business_description=business_description,
            intelligence_level=intelligence_level,
            tone=tone,
            business_hours=business_hours,
            off_hours_behavior=off_hours_behavior,
            rules=rules_list,
            faq_text=faq_text,
        )
        name = compiled["name"]
        agent_type = compiled["agent_type"]
        system_prompt = compiled["system_prompt"]
        model = compiled["llm_config"]["model"]
        temperature = compiled["llm_config"]["temperature"]
        max_tokens = compiled["llm_config"]["max_tokens"]
        tools = " ".join(compiled["tools"])
        short_term_buffer = compiled["memory_config"]["short_term"]["max_messages"]
        long_term_enabled = compiled["memory_config"]["long_term"]["enabled"]
        episodic_enabled = compiled["memory_config"]["episodic"]["enabled"]
        autonomous = compiled["governance_config"]["autonomy"]
        extra_data = compiled.get("extra_data", {})

    if agent_type not in AGENT_TYPES:
        return HTMLResponse(f"<h2>Tipo inválido: {agent_type}</h2><a href='/dashboard/agents'>Voltar</a>", status_code=422)
    # Seed paid-workflow binding for known vertical templates.
    if agent_type in ("car_dealership_us_lead_capture", "car_dealership_us_lead_follow_up"):
        _cd_profile = {
            "business_name": "Example Motors (US)",
            "services": [
                {"name": "New vehicle sales", "notes": "Quote from approved inventory/pricing system"},
                {"name": "Used vehicle sales"},
                {"name": "Trade-in appraisal", "notes": "Schedule in-person appraisal"},
            ],
            "hours": {
                "mon": "09:00-19:00", "tue": "09:00-19:00", "wed": "09:00-19:00",
                "thu": "09:00-19:00", "fri": "09:00-19:00", "sat": "10:00-18:00", "sun": "closed",
            },
            "escalation_rules": {
                "lawyer": "general_manager", "attorney": "general_manager",
                "lemon law": "general_manager", "warranty dispute": "service_manager",
                "financing complaint": "finance_manager",
            },
            "max_follow_ups": 2,
            "min_hours_between_follow_ups": 24,
        }
        seed = {
            "workflow_class": agent_type,
            "workflow_registry": "aios.verticals.car_dealership_us.workflows",
            "icm": {"workspace_id": "cd_us_ops", "stage_id": agent_type},
        }
        extra_data = {**seed, **extra_data}
        extra_data.setdefault("car_dealership_us_profile", _cd_profile)
    if not (0 <= temperature <= 2):
        return HTMLResponse("<h2>temperature 0..2</h2>", status_code=422)
    if not (256 <= max_tokens <= 16384):
        return HTMLResponse("<h2>max_tokens 256..16384</h2>", status_code=422)
    org_id = await _resolve_org_id(request)
    async with db_session() as db:
        # One name per org: two "Ana — SDR" would make logs, approvals and
        # channel attribution ambiguous about which agent acted.
        _dup = (await db.execute(
            select(Agent.id).where(
                Agent.org_id == org_id, Agent.name == name,
                Agent.id != (agent_id or ""),
            )
        )).scalars().first()
        if _dup:
            return HTMLResponse("<h2>Já existe um agente com este nome nesta organização</h2>", status_code=422)
        tools_list = [t.strip() for t in tools.replace(",", " ").split() if t.strip()]
        if tools_list:
            try:
                from aios.tools.registry import TOOL_REGISTRY as _REG
                _allowed = set(_REG.keys()) or {"calculator","web_search","send_email","read_file","current_datetime","http_get","http_request","code","transform","if_branch","wait","hubspot","pipedrive","rdstation","transcribe","lead_score","sql_query","python_sandbox"}
            except Exception:
                _allowed = {"calculator","web_search","send_email","read_file","current_datetime","http_get","http_request","code","transform","if_branch","wait","hubspot","pipedrive","rdstation","transcribe","lead_score","sql_query","python_sandbox"}
            _bad = [t for t in tools_list if t not in _allowed]
            if _bad:
                return HTMLResponse(f"<h2>tools inválidas: {_bad}</h2>", status_code=422)
        llm_config = {"model": model, "temperature": temperature, "max_tokens": max_tokens}
        if not (model or "").strip():
            llm_config.pop("model", None)  # no picker pick = no model assigned (archived stays modelless)
        # Routing tiers: only persist ladder values; blank/invalid omitted (= Automático).
        from aios.config import MODEL_TIERS as _MODEL_TIERS
        for _tier_key, _tier_val in (("min_tier", min_tier), ("max_tier", max_tier)):
            _tier_val = (_tier_val or "").strip()
            if _tier_val in _MODEL_TIERS:
                llm_config[_tier_key] = _tier_val
        memory_config = {
            "short_term": {"max_messages": short_term_buffer},
            "long_term": {"enabled": long_term_enabled, "top_k": 5},
            "episodic": {"enabled": episodic_enabled, "summarize_after": 10},
        }
        is_autonomous = autonomous is not None and autonomous in ("1", "on", "true", "True", "autonomous")
        # Dashboard exposes only level 1 (low risk) and level 2 (routine
        # operations within an explicit cap). High-risk level 4 remains an
        # API/governance decision and cannot be granted by this form.
        autonomy_level = 2 if autonomy_level == 2 else 1
        import math as _math
        try:
            autonomy_financial_limit_brl = float(autonomy_financial_limit_brl or 0)
        except (TypeError, ValueError):
            autonomy_financial_limit_brl = 0.0
        if not _math.isfinite(autonomy_financial_limit_brl) or autonomy_financial_limit_brl < 0:
            autonomy_financial_limit_brl = 0.0
        governance_config: dict = {
            "autonomous": is_autonomous,
            "autonomy": "autonomous" if is_autonomous else "draft",
            "autonomy_level": autonomy_level,
            "autonomy_financial_limit_brl": autonomy_financial_limit_brl,
            "max_trials": max(1, min(5, int(max_trials or 3))),
            "hitl_enabled": True,
            "hitl_value_threshold": max(0, int(hitl_threshold or 5000)),
            "hitl_discount_threshold": max(0, min(100, hitl_discount_threshold)),
            "max_tokens_per_run": 500_000,
            "allowed_tools": "__all__",
            "denied_tools": [],
            "max_iterations": 10,
        }
        if agent_id:
            agent = await db.get(Agent, agent_id)
            if agent and agent.org_id == org_id:
                if (agent.status or "") == "active" and not (model or "").strip():
                    return HTMLResponse("<h2>Agente ativo precisa de modelo atribuído</h2><p>Escolha um modelo no seletor antes de salvar.</p><a href='/dashboard/agents'>Voltar</a>", status_code=422)
                from sqlalchemy import select as _select, func as _func
                from aios.db.models import AgentVersion
                max_v = (await db.execute(_select(_func.max(AgentVersion.version)).where(AgentVersion.agent_id == agent.id))).scalar() or 0
                db.add(AgentVersion(agent_id=agent.id, org_id=agent.org_id, version=max_v+1, name=agent.name, system_prompt=agent.system_prompt, llm_config=dict(agent.llm_config or {}), tools=list(agent.tools or []), memory_config=dict(agent.memory_config or {}), governance_config=dict(agent.governance_config or {}), agent_type=agent.agent_type, change_note="pre-edit snapshot"))
                agent.name = name; agent.agent_type = agent_type
                agent.system_prompt = system_prompt; agent.llm_config = llm_config
                agent.tools = tools_list; agent.memory_config = memory_config
                agent.governance_config = governance_config
                if extra_data:
                    agent.extra_data = {**(agent.extra_data or {}), **extra_data}
                try:
                    await db.flush()
                except _IntegrityError:
                    await db.rollback()
                    return HTMLResponse("<h2>Já existe um agente com este nome nesta organização</h2>", status_code=422)
                db.add(AgentVersion(agent_id=agent.id, org_id=agent.org_id, version=max_v+2, name=agent.name, system_prompt=agent.system_prompt, llm_config=dict(agent.llm_config or {}), tools=list(agent.tools or []), memory_config=dict(agent.memory_config or {}), governance_config=dict(agent.governance_config or {}), agent_type=agent.agent_type, change_note="post-edit"))
        else:
            tpl = apply_template(agent_type) if agent_type != "custom" else None
            final_prompt = system_prompt.strip() if system_prompt.strip() else (tpl.get("system_prompt", "") if tpl else "")
            _is_default_llm = (model == "openai/gpt-4o" and temperature == 0.7 and max_tokens == 4096)
            final_llm = llm_config if not tpl or not _is_default_llm else tpl.get("llm_config", llm_config)
            # Form tiers win over template default; blank keeps template tier (if any).
            final_llm = dict(final_llm)
            for _tier_key in ("min_tier", "max_tier"):
                if _tier_key in llm_config:
                    final_llm[_tier_key] = llm_config[_tier_key]
            final_tools = tools_list if tools_list else (tpl.get("tools", []) if tpl else [])
            _is_default_mem = (short_term_buffer == 50 and not long_term_enabled and not episodic_enabled)
            final_mem = memory_config if not tpl or not _is_default_mem else tpl.get("memory_config", memory_config)
            agent = Agent(
                org_id=org_id,
                name=name, agent_type=agent_type,
                system_prompt=final_prompt,
                llm_config=final_llm,
                tools=final_tools,
                memory_config=final_mem,
                governance_config=governance_config,
                extra_data=extra_data or None,
            )
            db.add(agent)
            try:
                await db.flush()
            except _IntegrityError:
                await db.rollback()
                return HTMLResponse("<h2>Já existe um agente com este nome nesta organização</h2>", status_code=422)
            from aios.db.models import AgentVersion
            db.add(AgentVersion(agent_id=agent.id, org_id=agent.org_id, version=1, name=agent.name, system_prompt=agent.system_prompt, llm_config=dict(agent.llm_config or {}), tools=list(agent.tools or []), memory_config=dict(agent.memory_config or {}), governance_config=dict(agent.governance_config or {}), agent_type=agent.agent_type, change_note="initial"))
        try:
            await db.commit()
        except _IntegrityError:
            await db.rollback()
            return HTMLResponse("<h2>Já existe um agente com este nome nesta organização</h2>", status_code=422)
    return RedirectResponse("/dashboard/agents", status_code=303)


@router.post("/agents/{aid}/deploy")
async def agent_deploy(request: Request, aid: str):
    """Activate/verify an agent. Explicit POST (not a toggle); stop uses /stop."""
    org_id = await _org_filter(request)
    user_id = getattr(request.state, "user_id", None)
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        if not agent or agent.org_id != org_id:
            return RedirectResponse("/dashboard/agents", status_code=303)
        from aios.core.deployment import DeploymentError, deploy_and_verify

        try:
            await deploy_and_verify(db, agent, org_id, user_id=user_id)
        except DeploymentError as exc:
            return RedirectResponse(
                f"/dashboard/agents?deploy=failed&reason={quote(str(exc))}",
                status_code=303,
            )
    return RedirectResponse("/dashboard/agents?deploy=ok", status_code=303)


@router.post("/agents/{aid}/stop")
async def agent_stop(request: Request, aid: str):
    """Deactivate an agent (status=draft, stop running instances). Explicit POST."""
    org_id = await _org_filter(request)
    user_id = getattr(request.state, "user_id", None)
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        if not agent or agent.org_id != org_id:
            return RedirectResponse("/dashboard/agents", status_code=303)
        agent.status = "draft"
        rows = (
            await db.execute(
                select(AgentInstance).where(
                    AgentInstance.agent_id == aid,
                    AgentInstance.org_id == org_id,
                    AgentInstance.status == "running",
                )
            )
        ).scalars().all()
        for inst in rows:
            inst.status = "stopped"
        await log_audit(db, org_id, "agent.stop", "agent", user_id=user_id,
                        resource_id=aid, details={"name": agent.name})
        await db.commit()
    return RedirectResponse("/dashboard/agents?deploy=stopped", status_code=303)


@router.post("/agents/{aid}/verify")
async def agent_verify(request: Request, aid: str):
    org_id = await _org_filter(request)
    user_id = getattr(request.state, "user_id", None)
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        if not agent or agent.org_id != org_id:
            return JSONResponse({"error": "not found"}, status_code=404)
        from aios.core.deployment import DeploymentError, verify_agent

        try:
            result = await verify_agent(db, agent, org_id, user_id=user_id)
        except DeploymentError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=exc.status_code)
    return JSONResponse({"ok": True, "evidence": result["evidence"]})


@router.post("/agents/verify-fleet")
async def agent_verify_fleet(request: Request):
    """Queue background verification for every active agent in the org."""
    org_id = await _org_filter(request)
    user_id = getattr(request.state, "user_id", None)
    async with db_session() as db:
        from aios.core.fleet_verify import FleetVerifyError, start_fleet_verification

        try:
            state = await start_fleet_verification(db, org_id, user_id=user_id)
        except FleetVerifyError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)
    return JSONResponse({"ok": True, "state": state})


@router.get("/agents/verify-fleet")
async def agent_verify_fleet_status(request: Request):
    org_id = await _org_filter(request)
    from aios.core.fleet_verify import get_fleet_state

    return JSONResponse({"ok": True, "state": await get_fleet_state(org_id)})


@router.post("/agents/verify-fleet/cancel")
async def agent_verify_fleet_cancel(request: Request):
    org_id = await _org_filter(request)
    from aios.core.fleet_verify import cancel_fleet_verification

    return JSONResponse({"ok": True, "state": await cancel_fleet_verification(org_id)})


@router.post("/agents/{aid}/test")
async def agent_test(request: Request, aid: str, message: str = Form("Olá, teste rápido")):
    """Dry-run 1 caso antes de ativar — reusa sandbox proxy."""
    from fastapi.responses import JSONResponse
    org_id = await _org_filter(request)
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        if not agent or agent.org_id != org_id:
            return JSONResponse({"error": "not found"}, status_code=404)
        from aios.core.agent import AgentRuntime
        import uuid
        cid = f"test_{uuid.uuid4().hex[:8]}"
        runtime = AgentRuntime(agent, None)
        try:
            out = await runtime.run(cid, message, db)
            return JSONResponse({"ok": True, "output": out[:2000]})
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)[:500]}, status_code=200)


@router.get("/api/models")
async def api_models(refresh: bool = False):
    """Live model list from OpenRouter plus the direct/local extras.

    The picker must not drift: a hardcoded list goes stale the week a provider
    ships a model. OpenRouter's catalog is the source of truth and is cached by
    ``model_select.fetch_catalog`` for 6h; ``?refresh=1`` bypasses the cache.
    Falls back to the static pricing map when the catalog is unreachable.
    """
    from fastapi.responses import JSONResponse

    from aios.core.model_select import fetch_catalog

    try:
        models = _catalog_models(await fetch_catalog(force=refresh))
    except Exception:
        logger.warning("OpenRouter catalog unavailable, using static model list", exc_info=True)
        models = []

    if not models:
        models = [
            {"model": m, "name": m, "input": inp, "output": out,
             "context": 0, "created": 0}
            for m, (inp, out) in MODEL_PRICING.items()
        ]

    known = {m["model"] for m in models}
    for model_id, inp, out in LOCAL_MODELS:
        if model_id not in known:
            models.append({
                "model": model_id, "name": model_id, "input": inp, "output": out,
                "context": 0, "created": 0,
            })
    for m in models:
        m["cost_estimate"] = round(
            (m["input"] * 4096 / 1000 + m["output"] * 4096 / 1000 * 0.5) / 100, 4
        )
    return JSONResponse(models)


@router.get("/agents/wizard", response_class=HTMLResponse)
async def agent_wizard(request: Request):
    return await _render("wizard.html", request, title="Assistente — Novo Agente", agent_types=AGENT_TYPES)


# ─── Voice agents (Kokoro) — 4 passos claros ───

@router.get("/voice", response_class=HTMLResponse)
async def voice_page(request: Request):
    org_id = await _org_filter(request)
    if not await _voice_allowed(org_id):
        return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)
    async with db_session() as db:
        teams = (await db.execute(select(Team).where(Team.org_id == org_id).order_by(Team.name))).scalars().all()
    return await _render("voice.html", request, title="Voz", teams=teams)


@router.post("/voice/preview")
async def voice_preview(request: Request):
    from fastapi.responses import JSONResponse as _JSONResponse

    if not await _voice_allowed(await _org_filter(request)):
        return _JSONResponse({"error": "not found"}, status_code=404)
    # proxy to Kokoro TTS internal: http://voice-tts-kokoro:8880/v1/audio/speech
    try:
        body = await request.json()
        text = (body.get("text") or "Olá")[:500]
        voice = body.get("voice") or "pm_alex"
        tts_model = body.get("tts_model") or body.get("model") or "kokoro"
        # map ptbr → pm_alex already in UI, but accept any
        import httpx
        from fastapi.responses import Response
        kokoro = "http://voice-tts-kokoro:8880/v1/audio/speech"
        # try internal, fallback to localhost:8880 if running outside docker
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.post(kokoro, json={"model": tts_model, "input": text, "voice": voice}, headers={"Content-Type": "application/json"})
                if r.status_code == 200 and r.content:
                    return Response(content=r.content, media_type=r.headers.get("content-type", "audio/mpeg"), headers={"Content-Length": str(len(r.content))})
        except Exception:
            pass
        # fallback: try localhost
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post("http://localhost:8880/v1/audio/speech", json={"model": tts_model, "input": text, "voice": voice}, headers={"Content-Type": "application/json"})
            if r.status_code == 200 and r.content:
                return Response(content=r.content, media_type=r.headers.get("content-type", "audio/mpeg"))
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "Kokoro TTS ainda iniciando (warmup ~60s) ou fora — aguarde 1 min e tente de novo"}, status_code=502)
    except Exception as e:
        from fastapi.responses import JSONResponse
        return JSONResponse({"error": str(e)[:200]}, status_code=500)


@router.post("/voice/create")
async def voice_create(request: Request, name: str = Form(...), agent_type: str = Form("sdr"), model: str = Form("openai/gpt-4o-mini"), voice: str = Form("pm_alex"), tts_model: str = Form("kokoro"), extra_prompt: str = Form(""), team_id: str = Form("")):
    org_id = await _resolve_org_id(request)
    if not await _voice_allowed(org_id):
        return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)
    if agent_type not in ("sdr", "closer", "support"):
        agent_type = "sdr"
    # use template 10-section
    tpl = apply_template(agent_type) if agent_type in TEMPLATES else None
    system_prompt = tpl.get("system_prompt", "") if tpl else ""
    if extra_prompt.strip():
        system_prompt = (system_prompt.rstrip() + "\n\n[Instruções extras do usuário]\n" + extra_prompt.strip())
    llm_config = {"model": model, "temperature": 0.6 if agent_type != "support" else 0.4, "max_tokens": 4096}
    tools = tpl.get("tools", []) if tpl else []
    memory_config = tpl.get("memory_config", {"short_term": {"max_messages": 50}, "long_term": {"enabled": True, "top_k": 5}, "episodic": {"enabled": True, "summarize_after": 10}}) if tpl else {"short_term": {"max_messages": 50}}
    # store voice choice in governance_config (Agent has no extra_data)
    # tts_model: kokoro | tts-1 | tts-1-hd | gpt-4o-mini-tts | eleven_turbo_v2 | eleven_multilingual_v2 | cartesia/sonic-3
    tts_engine = "kokoro" if tts_model in ("kokoro","kokoro-int8","piper","xtts","tts-1","tts-1-hd","gpt-4o-mini-tts","gpt-4o-tts","gpt-4o-tts-mini") else ("elevenlabs" if "eleven" in tts_model else "cartesia" if "cartesia" in tts_model else "kokoro")
    voice_cfg = {"voice": {"voice_id": voice, "tts_engine": tts_engine, "tts_model": tts_model, "kokoro_url": "http://voice-tts-kokoro:8880/v1", "llm_model": model}}
    # merge with existing governance_config if any
    gov = dict(tpl.get("governance_config", {}) if tpl else {})
    gov.update(voice_cfg)
    team_id_ok = None
    async with db_session() as db:
        if await _agent_name_taken(db, org_id, name):
            return HTMLResponse("<h2>Já existe um agente com este nome nesta organização</h2>", status_code=422)
        agent = Agent(org_id=org_id, name=name, agent_type=agent_type, system_prompt=system_prompt, llm_config=llm_config, tools=tools, memory_config=memory_config, governance_config=gov)
        db.add(agent)
        await db.flush()
        from aios.db.models import AgentVersion
        db.add(AgentVersion(agent_id=agent.id, org_id=agent.org_id, version=1, name=agent.name, system_prompt=agent.system_prompt, llm_config=dict(agent.llm_config or {}), tools=list(agent.tools or []), memory_config=dict(agent.memory_config or {}), governance_config=dict(agent.governance_config or {}), agent_type=agent.agent_type, change_note="voice wizard"))
        if team_id.strip():
            team = await db.get(Team, team_id.strip())
            if team and team.org_id == org_id:
                existing = (await db.execute(select(func.count()).select_from(team_agents).where(team_agents.c.team_id == team.id))).scalar() or 0
                await db.execute(team_agents.insert().values(team_id=team.id, agent_id=agent.id, priority=existing))
                team_id_ok = team.id
        await db.commit()
    if team_id_ok:
        return RedirectResponse(f"/dashboard/agents/teams/{team_id_ok}/edit", status_code=303)
    return RedirectResponse("/dashboard/agents", status_code=303)


@router.get("/agents/{aid}/delete")
async def agent_delete(request: Request, aid: str):
    # Soft-archive, same as API DELETE: hard delete breaks FK references
    # (versions/teams/skills/conversations) and destroys the record the
    # archived section exists to preserve. Archived = no model assigned.
    org_id = await _org_filter(request)
    async with db_session() as db:
        agent = await db.get(Agent, aid)
        if agent and agent.org_id == org_id:
            agent.status = "archived"
            _llm = dict(agent.llm_config or {})
            _llm.pop("model", None)
            agent.llm_config = _llm
            await db.commit()
    return RedirectResponse("/dashboard/agents", status_code=303)


# ─── Team CRUD ───

def _team_graph(teams, agents):
    """Nodes/edges for the teams map canvas. Pure function (unit-tested).

    Nodes: one per team, one per agent that belongs to a team (or to none —
    those land in a "Sem equipe" column so orphans are visible). Edges:
    orchestrator → team, manager → team, team → member. An agent in more
    than one team is flagged shared and its extra edges render dashed.
    """
    by_id = {a.id: a for a in (agents or [])}
    member_of = {}
    for t in teams or []:
        for m in t.agents or []:
            member_of.setdefault(getattr(m, "id", None), []).append(t.id)

    nodes, edges = [], []
    for t in teams or []:
        nodes.append({
            "id": f"team:{t.id}", "kind": "team", "label": t.name,
            "strategy": getattr(t, "routing_strategy", "") or "",
            "url": f"/dashboard/agents/teams/{t.id}/edit",
        })
        seen = set()
        for role, aid in (
            ("orchestrator", getattr(t, "orchestrator_agent_id", None)),
            ("manager", getattr(t, "manager_agent_id", None)),
        ):
            if aid and by_id.get(aid) and aid not in seen:
                seen.add(aid)
                edges.append({"from": f"agent:{aid}", "to": f"team:{t.id}", "kind": role})
        for m in t.agents or []:
            mid = getattr(m, "id", None)
            if not mid or not by_id.get(mid) or mid in seen:
                continue
            seen.add(mid)
            edges.append({"from": f"team:{t.id}", "to": f"agent:{mid}", "kind": "member"})
    for a in agents or []:
        teams_of = member_of.get(a.id, [])
        nodes.append({
            "id": f"agent:{a.id}", "kind": "agent", "label": a.name,
            "status": getattr(a, "status", "") or "",
            "shared": len(teams_of) > 1,
            "orphan": not teams_of,
            "url": f"/dashboard/agents/{a.id}/edit",
        })
    return {"nodes": nodes, "edges": edges}


# Teams live under /dashboard/agents/teams (agents menu). Old /dashboard/teams
# URLs (bookmarks, external links, cached pages) 307-redirect there, preserving
# method+body so legacy POST forms keep working.
@router.api_route("/teams", methods=["GET", "POST"])
@router.api_route("/teams/{rest:path}", methods=["GET", "POST"])
async def teams_legacy_redirect(request: Request, rest: str = ""):
    target = "/dashboard/agents/teams/" + rest if rest else "/dashboard/agents/teams"
    if request.url.query:
        target += "?" + request.url.query
    return RedirectResponse(target, status_code=307)


@router.get("/agents/teams/map", response_class=HTMLResponse)
async def team_map(request: Request):
    org_id = await _org_filter(request)
    async with db_session() as db:
        teams = (await db.execute(
            select(Team).options(selectinload(Team.agents)).where(Team.org_id == org_id).order_by(Team.created_at.desc())
        )).scalars().all()
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
    return await _render("teams_map.html", request, title="Mapa de equipes", graph=_team_graph(teams, agents))


async def _recent_activity(db, org_id: str, minutes: int = 30) -> dict[str, str]:
    """agent_id -> ISO timestamp of its latest message in the window.

    Read from the messages table (not scheduler/health procesos state) so it
    is correct across processes: the dashboard process never sees worker runs
    in its own memory, but every run leaves message rows. Never raises.
    """
    try:
        from aios.db.models import Message

        since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        rows = (await db.execute(
            select(Message.agent_id, func.max(Message.created_at))
            .where(
                Message.org_id == org_id,
                Message.agent_id.is_not(None),
                Message.created_at >= since,
            )
            .group_by(Message.agent_id)
        )).all()
        return {aid: ts.isoformat() for aid, ts in rows if aid and ts}
    except Exception:
        logger.debug("recent activity failed", exc_info=True)
        return {}


def _empty_ops() -> dict:
    return {
        "pending_approvals": {"total": 0, "by_agent": {}, "by_team": {}},
        "routines": [],
        "routine_badges": {"by_agent": {}, "by_team": {}},
        "failed_night_jobs": {"total": 0, "recent": []},
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _routine_badge(routine, now: datetime) -> str:
    last_status = str(getattr(routine, "last_status", "") or "").lower()
    enabled = bool(getattr(routine, "enabled", False))
    mode = str(getattr(routine, "mode", "") or "").lower()
    next_run_at = getattr(routine, "next_run_at", None)
    if next_run_at is not None and next_run_at.tzinfo is None:
        next_run_at = next_run_at.replace(tzinfo=timezone.utc)
    if last_status == "failed":
        return "failed"
    if last_status == "running":
        return "running"
    if enabled and next_run_at is not None and next_run_at < now - timedelta(minutes=15):
        return "stale"
    if not enabled:
        return "disabled"
    if mode in {"reactive", "hybrid"}:
        return "reactive"
    return "ok"


def _merge_routine_badge(current: str | None, incoming: str) -> str:
    order = ["failed", "running", "stale", "reactive", "ok", "disabled"]
    if current is None:
        return incoming
    return current if order.index(current) <= order.index(incoming) else incoming


def _routine_is_failed_night(routine) -> bool:
    last_status = str(getattr(routine, "last_status", "") or "").lower()
    if last_status != "failed":
        return False
    hay = " ".join([
        str(getattr(routine, "source_type", "") or ""),
        str(getattr(routine, "job_name", "") or ""),
        str(getattr(routine, "name", "") or ""),
        str(getattr(routine, "routine_id", "") or ""),
    ]).lower()
    return any(token in hay for token in ("night", "fixed", "maintenance", "backup", "cron", "tick"))


def _project_routine(routine) -> dict:
    def _iso(dt):
        if dt is None:
            return None
        if getattr(dt, "tzinfo", None) is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()

    return {
        "routine_id": getattr(routine, "routine_id", None),
        "name": getattr(routine, "name", None),
        "source_type": getattr(routine, "source_type", None),
        "enabled": bool(getattr(routine, "enabled", False)),
        "mode": getattr(routine, "mode", None),
        "last_status": getattr(routine, "last_status", None),
        "last_run_at": _iso(getattr(routine, "last_run_at", None)),
        "next_run_at": _iso(getattr(routine, "next_run_at", None)),
        "job_name": getattr(routine, "job_name", None),
        "agent_id": getattr(routine, "agent_id", None),
        "team_id": getattr(routine, "team_id", None),
    }


def _build_teams_map_ops(*, teams, pending_rows, routines, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    ops = _empty_ops()
    ops["generated_at"] = now.isoformat()

    agent_to_teams: dict[str, list[str]] = {}
    for team in teams or []:
        tid = str(getattr(team, "id", ""))
        for member in getattr(team, "agents", None) or []:
            aid = str(getattr(member, "id", ""))
            if aid:
                agent_to_teams.setdefault(aid, []).append(tid)

    by_agent: dict[str, int] = {}
    by_team: dict[str, int] = {}
    total = 0
    for row in pending_rows or []:
        total += 1
        aid = str(getattr(row, "agent_id", "") or "")
        if not aid:
            continue
        by_agent[aid] = by_agent.get(aid, 0) + 1
        for tid in agent_to_teams.get(aid, []):
            by_team[tid] = by_team.get(tid, 0) + 1
    ops["pending_approvals"] = {"total": total, "by_agent": by_agent, "by_team": by_team}

    routines = list(routines or [])
    routines.sort(key=lambda r: (
        str(getattr(r, "last_status", "") or "") != "failed",
        str(getattr(r, "name", "") or "").lower(),
        str(getattr(r, "routine_id", "") or ""),
    ))
    ops["routines"] = [_project_routine(r) for r in routines[:60]]

    badges_agent: dict[str, str] = {}
    badges_team: dict[str, str] = {}
    for routine in routines:
        badge = _routine_badge(routine, now)
        aid = str(getattr(routine, "agent_id", "") or "")
        tid = str(getattr(routine, "team_id", "") or "")
        if aid:
            badges_agent[aid] = _merge_routine_badge(badges_agent.get(aid), badge)
            for mapped_tid in agent_to_teams.get(aid, []):
                badges_team[mapped_tid] = _merge_routine_badge(badges_team.get(mapped_tid), badge)
        if tid:
            badges_team[tid] = _merge_routine_badge(badges_team.get(tid), badge)
    ops["routine_badges"] = {"by_agent": badges_agent, "by_team": badges_team}

    failed_night = [r for r in routines if _routine_is_failed_night(r)]
    ops["failed_night_jobs"] = {
        "total": len(failed_night),
        "recent": [_project_routine(r) for r in failed_night[:10]],
    }
    return ops


async def _teams_map_ops(db, org_id: str, teams) -> dict:
    now = datetime.now(timezone.utc)
    pending_rows = []
    routines = []
    try:
        from aios.db.models import PendingAction

        pending_rows = (await db.execute(
            select(PendingAction.agent_id)
            .where(PendingAction.org_id == org_id, PendingAction.status == "pending")
        )).all()
        pending_rows = [types.SimpleNamespace(agent_id=row[0]) for row in pending_rows]
    except Exception:
        logger.debug("teams map pending approvals failed", exc_info=True)
        pending_rows = []
    try:
        from aios.core.routines import list_routines

        routines = await list_routines(db, org_id, include_disabled=True)
    except Exception:
        logger.debug("teams map routines failed", exc_info=True)
        routines = []
    try:
        return _build_teams_map_ops(teams=teams, pending_rows=pending_rows, routines=routines, now=now)
    except Exception:
        logger.debug("teams map ops build failed", exc_info=True)
        return _empty_ops()


@router.get("/agents/teams/map/data")
async def team_map_data(request: Request):
    """Live payload for the map canvas: structure + recent activity.

    The page embeds the initial graph in HTML; it polls here (~15s) for
    freshness. Structure changes apply on reload — this endpoint only moves
    the activity timestamps, so polling never yanks the user's pan/zoom.
    """
    org_id = await _org_filter(request)
    async with db_session() as db:
        teams = (await db.execute(
            select(Team).options(selectinload(Team.agents)).where(Team.org_id == org_id).order_by(Team.created_at.desc())
        )).scalars().all()
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        activity = await _recent_activity(db, org_id)
        ops = await _teams_map_ops(db, org_id, teams)
    return {"ok": True, "graph": _team_graph(teams, agents), "activity": activity, "ops": ops}


@router.get("/agents/teams", response_class=HTMLResponse)
async def team_list(request: Request):
    org_id = await _org_filter(request)
    _set_mode = (request.query_params.get("set_mode") or "").strip()
    if _set_mode in ("single", "multi"):
        await _set_org_agent_mode(org_id, _set_mode)
    async with db_session() as db:
        _org = await db.get(Organization, org_id)
        agent_mode = ((_org.extra_data or {}).get("agent_mode") if _org else None) or "single"
        teams = (await db.execute(
            select(Team).options(selectinload(Team.agents)).where(Team.org_id == org_id).order_by(Team.created_at.desc())
        )).scalars().all()
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        compat_scores = {t.id: _team_compatibility(t.agents or []) for t in teams}
    from aios.core.team_presets import TEAM_PRESETS
    from aios.templates import TEMPLATES

    return await _render("teams.html", request, title="Equipes", teams=teams, agents=agents, compat_scores=compat_scores, presets=TEAM_PRESETS, agent_mode=agent_mode, hire_templates=sorted(TEMPLATES.keys()))


@router.post("/agents/teams/business-setup")
async def team_business_setup(request: Request):
    """Create the coordinator and the missing business functions. Idempotent."""
    org_id = await _org_filter(request)
    from aios.core.org_bootstrap import ensure_business_setup

    try:
        result = await ensure_business_setup(org_id)
    except Exception:
        logger.exception("business setup failed org=%s", org_id)
        return RedirectResponse("/dashboard/agents/teams?error=business-setup", status_code=303)
    return RedirectResponse(
        f"/dashboard/agents/teams?business_setup={result['created_teams']}", status_code=303
    )


@router.get("/agents/teams/new", response_class=HTMLResponse)
async def team_new_form(request: Request):
    org_id = await _org_filter(request)
    async with db_session() as db:
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
    return await _render("team_form.html", request, title="Nova Equipe",
                   team=None, agents=agents, strategies=ROUTING_STRATEGIES)


@router.get("/agents/teams/{tid}/edit", response_class=HTMLResponse)
async def team_edit_form(request: Request, tid: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        team = await db.get(
            Team, tid,
            options=(selectinload(Team.agents),)
        )
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        if not team:
            return RedirectResponse("/dashboard/agents/teams", status_code=303)
    return await _render("team_form.html", request, title="Editar Equipe",
                   team=team, agents=agents, strategies=ROUTING_STRATEGIES)


@router.get("/agents/teams/{tid}/recommend-orchestrator")
async def recommend_orchestrator(request: Request, tid: str):
    """Org-scoped: this renders another org's team and agent names. Previously it
    took no request/user at all, relying only on middleware authentication, and
    returned agent names for any team id."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        team = await db.get(Team, tid)
        if team and team.org_id != org_id:
            team = None
        if team and team.agents:
            rec = _orchestrator_recommendation(team.agents)
            agents_list = [a for a in team.agents]
            return HTMLResponse(f"""
            <div style="font-size:0.8125rem;color:var(--accent);padding:0.5rem 0">
                Recomendação: <strong>{next((a.name for a in agents_list if a.id == rec), '—')}</strong>
                (com base na hierarquia de funções)
            </div>""")
    return HTMLResponse("<div style='font-size:0.8125rem;color:var(--text-tertiary);padding:0.5rem 0'>Selecione os agentes primeiro</div>")


@router.post("/agents/teams/save")
async def team_save(
    request: Request,
    team_id: str = Form(""),
    name: str = Form(...),
    routing_strategy: str = Form("supervisor"),
    orchestrator_agent_id: str = Form(""),
    manager_agent_id: str = Form(""),
    agent_ids: list[str] = Form(default=[]),
):
    org_id = await _resolve_org_id(request)
    async with db_session() as db:
        agent_count = (await db.execute(select(func.count(Agent.id)).where(Agent.org_id == org_id))).scalar() or 0
        if agent_count > 0 and not orchestrator_agent_id:
            return RedirectResponse("/dashboard/agents/teams/new?error=orchestrator-required", status_code=303)
        # todo time tem manager: um time sem lider nao escala nem escala sozinho
        if agent_count > 0 and not manager_agent_id:
            return RedirectResponse("/dashboard/agents/teams/new?error=manager-required", status_code=303)
        # validate orchestrator/manager belong to org and in list
        if orchestrator_agent_id:
            _o = await db.get(Agent, orchestrator_agent_id)
            if not _o or _o.org_id != org_id:
                return HTMLResponse("<h2>Orquestrador inválido</h2>", status_code=422)
        if manager_agent_id:
            _m = await db.get(Agent, manager_agent_id)
            if not _m or _m.org_id != org_id:
                return HTMLResponse("<h2>Manager inválido</h2>", status_code=422)

        all_ids = list(agent_ids)
        if orchestrator_agent_id and orchestrator_agent_id not in all_ids:
            all_ids.append(orchestrator_agent_id)
        if manager_agent_id and manager_agent_id not in all_ids:
            all_ids.append(manager_agent_id)
        # tool conflict check
        if all_ids:
            _agents = (await db.execute(select(Agent).where(Agent.id.in_(all_ids), Agent.org_id == org_id))).scalars().all()
            if len(_agents) != len(set(all_ids)):
                return HTMLResponse("<h2>Agente inválido ou de outra org</h2>", status_code=422)
            _conf = _tool_conflicts([a.tools or [] for a in _agents], [a.agent_type for a in _agents])
            if _conf:
                return HTMLResponse(f"<h2>Conflito de tools: {'; '.join(_conf)}</h2>", status_code=422)

        if team_id:
            team = await db.get(Team, team_id)
            if team and team.org_id == org_id:
                team.name = name; team.routing_strategy = routing_strategy
                team.orchestrator_agent_id = orchestrator_agent_id or None
                team.manager_agent_id = manager_agent_id or None
                # clear + re-assign agents via table to avoid lazy load
                await db.execute(team_agents.delete().where(team_agents.c.team_id == team.id))
                for priority, aid in enumerate(all_ids):
                    await db.execute(team_agents.insert().values(team_id=team.id, agent_id=aid, priority=priority))
        else:
            team = Team(
                org_id=org_id,
                name=name, routing_strategy=routing_strategy,
                orchestrator_agent_id=orchestrator_agent_id or None,
                manager_agent_id=manager_agent_id or None,
            )
            db.add(team); await db.flush()
            for priority, aid in enumerate(all_ids):
                await db.execute(team_agents.insert().values(team_id=team.id, agent_id=aid, priority=priority))
        await db.commit()
    return RedirectResponse("/dashboard/agents/teams", status_code=303)


@router.post("/agents/teams/quick-create")
async def team_quick_create(request: Request, template: str = Form(...)):
    org_id = await _resolve_org_id(request)
    from aios.db.models import Agent
    async with db_session() as db:
        # find agents by type
        agents = (await db.execute(select(Agent).where(Agent.org_id==org_id))).scalars().all()
        by_type: dict[str, list] = {}
        for a in agents:
            by_type.setdefault(a.agent_type, []).append(a)
        # also check Follow-up by name
        followup = next((a for a in agents if a.name=="Follow-up"), None)

        templates = {
            "followup": {"name": "Squad Follow-up", "strategy": "hierarchical", "types": ["sdr", "support", "closer"], "orchestrator_type": "support", "manager_type": "manager"},
            "comercial": {"name": "Time Comercial", "strategy": "hierarchical", "types": ["sdr", "closer", "manager"], "orchestrator_type": "closer", "manager_type": "manager"},
            "suporte": {"name": "Time Suporte", "strategy": "hierarchical", "types": ["support", "manager"], "orchestrator_type": "support", "manager_type": "manager"},
            "dados": {"name": "Time Dados", "strategy": "hierarchical", "types": ["data_analyst", "data_scientist", "manager"], "orchestrator_type": "data_scientist", "manager_type": "manager"},
            "deal_desk": {"name": "Deal Desk Governado", "strategy": "hierarchical", "types": ["deal_auditor", "pricing_guardian", "evidence_compiler", "human_auditor", "manager"], "orchestrator_type": "deal_auditor", "manager_type": "manager"},
        }
        cfg = templates.get(template, templates["followup"])
        # pick agents
        member_ids = []
        for t in cfg["types"]:
            if t == "support" and followup and template=="followup":
                member_ids.append(followup.id)
            elif by_type.get(t):
                member_ids.append(by_type[t][0].id)
        # dedupe
        member_ids = list(dict.fromkeys(member_ids))
        if not member_ids:
            return RedirectResponse("/dashboard/agents/teams/new?error=no-agents", status_code=303)
        # find orchestrator/manager
        orch_id = None
        mgr_id = None
        # orchestrator: prefer Follow-up for followup, else type
        if template=="followup" and followup:
            orch_id = followup.id
        elif by_type.get(str(cfg["orchestrator_type"])):
            orch_id = by_type[str(cfg["orchestrator_type"])][0].id
        elif member_ids:
            orch_id = member_ids[0]
        if by_type.get(str(cfg["manager_type"])):
            mgr_id = by_type[str(cfg["manager_type"])][0].id
        if not mgr_id:
            # todo time tem manager — quick-create nao pode contornar a regra
            return RedirectResponse("/dashboard/agents/teams/new?error=manager-required", status_code=303)
        # ensure orch/mgr in members
        if orch_id and orch_id not in member_ids:
            member_ids.append(orch_id)
        if mgr_id and mgr_id not in member_ids:
            member_ids.append(mgr_id)
        handoff_config = {
            "enabled": True,
            "manager_handles": ["coordination", "escalation", "quality_review"],
            "auto_escalate": True,
            "handoff_chain": "orchestrator->manager->agent"
        }
        team = Team(org_id=org_id, name=cfg["name"], routing_strategy="hierarchical", orchestrator_agent_id=orch_id, manager_agent_id=mgr_id, handoff_config=handoff_config)
        db.add(team); await db.flush()
        for pri, aid in enumerate(member_ids):
            await db.execute(team_agents.insert().values(team_id=team.id, agent_id=aid, priority=pri))
        await db.commit()
    return RedirectResponse("/dashboard/agents/teams", status_code=303)

@router.post("/agents/teams/preset-install")
async def team_preset_install(request: Request):
    org_id = await _resolve_org_id(request)
    from aios.core.team_presets import install_team_preset

    form = await request.form()
    preset_id = str(form.get("preset_id", "") or "")
    counts: dict[str, int] = {}
    for key, value in form.items():
        if not key.startswith("count__"):
            continue
        try:
            counts[key[len("count__"):]] = int(str(value))
        except (TypeError, ValueError):
            continue
    try:
        await install_team_preset(org_id, preset_id, counts)
    except ValueError as exc:
        msg = str(exc)
        if "quota" in msg:
            error = "preset-quota"
        elif "exists" in msg:
            error = "preset-exists"
        else:
            error = "preset-invalid"
        return RedirectResponse(f"/dashboard/agents/teams?error={error}", status_code=303)
    return RedirectResponse("/dashboard/agents/teams?preset=1", status_code=303)


@router.post("/agents/teams/{tid}/hire")
async def team_hire_member(request: Request, tid: str):
    """Human-initiated hire from the team card modal. The clicking user is
    the approving authority; manager/autoscale hires go through HITL."""
    org_id = await _resolve_org_id(request)
    form = await request.form()
    role_template = (str(form.get("role_template", "") or "")).strip()
    justification = (str(form.get("justification", "") or "")).strip()
    call_name = (str(form.get("call_name", "") or "")).strip()
    lang = (str(form.get("lang", "") or "")).strip().lower()
    if not justification:
        return RedirectResponse("/dashboard/agents/teams?hire_error=justification", status_code=303)
    if not role_template:
        return RedirectResponse("/dashboard/agents/teams?hire_error=role", status_code=303)
    from aios.core.team_presets import hire_team_member

    user_id = getattr(request.state, "user_id", "") or ""
    try:
        await hire_team_member(
            org_id, tid, role_template,
            requested_by=user_id, justification=justification,
            custom_call_name=call_name, locale=lang or "pt",
        )
    except ValueError as exc:
        msg = str(exc)
        if "quota" in msg:
            error = "hire-quota"
        elif "max reached" in msg:
            error = "hire-max"
        elif "name taken" in msg:
            error = "hire-name"
        elif "not found" in msg:
            error = "hire-team"
        else:
            error = "hire-error"
        return RedirectResponse(f"/dashboard/agents/teams?hire_error={error}", status_code=303)
    except Exception:
        logger.exception("team hire failed")
        return RedirectResponse("/dashboard/agents/teams?hire_error=hire-error", status_code=303)
    return RedirectResponse("/dashboard/agents/teams?hired=1", status_code=303)


@router.get("/agents/teams/{tid}/delete")
async def team_delete(request: Request, tid: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        team = await db.get(Team, tid)
        if team and team.org_id == org_id:
            await db.delete(team); await db.commit()
    return RedirectResponse("/dashboard/agents/teams", status_code=303)


# ─── Conversations, Channels (unchanged) ───

@router.get("/conversations", response_class=HTMLResponse)
async def conversation_list(request: Request, q: str = "", page: int = 1, agent_id: str = ""):
    org_id = await _org_filter(request)
    per = 20
    async with db_session() as db:
        base = select(Conversation).where(Conversation.org_id == org_id)
        if agent_id:
            base = base.where(Conversation.agent_id == agent_id)
        if q:
            base = base.where((Conversation.channel.ilike(f"%{q}%")) | (Conversation.external_id.ilike(f"%{q}%")))
        total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
        convs = (await db.execute(base.order_by(Conversation.created_at.desc()).limit(per).offset((page-1)*per))).scalars().all()
        await _decorate_conversation_rows(db, convs)
    return await _render("conversations.html", request, title="Conversas", conversations=convs, q=q, page=page, total=total, per=per, agent_id=agent_id)


@router.post("/conversations/{conv_id}/handover")
async def conversation_handover(request: Request, conv_id: str, action: str = Form("take")):
    org_id = await _org_filter(request)
    async with db_session() as db:
        conv = await db.get(Conversation, conv_id)
        if not conv or conv.org_id != org_id:
            return RedirectResponse("/dashboard/conversations", status_code=303)
        extra = dict(conv.extra_data or {})
        h = dict(extra.get("handover", {}))
        if action == "take":
            h.update({"status": "human", "at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()})
        else:
            h.update({"status": "bot", "at": None})
        extra["handover"] = h
        conv.extra_data = extra
        await db.commit()
    return RedirectResponse(f"/dashboard/conversations/{conv_id}", status_code=303)


@router.post("/conversations/{conv_id}/human")
async def conversation_human_reply(request: Request, conv_id: str, content: str = Form(...)):
    org_id = await _org_filter(request)
    async with db_session() as db:
        conv = await db.get(Conversation, conv_id)
        if not conv or conv.org_id != org_id:
            return RedirectResponse("/dashboard/conversations", status_code=303)
        msg = Message(conversation_id=conv_id, role="assistant", content=content, org_id=org_id, extra_data={"human": True})
        db.add(msg)
        await db.commit()
        # deliver via channel
        try:
            from aios.channels.manager import manager as _mgr

            ch_conn = await db.get(__import__("aios.db.models", fromlist=["ChannelConnection"]).ChannelConnection, conv.channel_connection_id) if conv.channel_connection_id else None
            if ch_conn:
                ch = _mgr.build(ch_conn)
                from aios.channels.base import OutboundMessage

                await ch.send(OutboundMessage(text=content, conversation_id=conv_id, channel_connection_id=ch_conn.id, extra_data={"from_number": (conv.extra_data or {}).get("from_number", "")}))
        except Exception:
            pass
    return RedirectResponse(f"/dashboard/conversations/{conv_id}", status_code=303)


@router.get("/conversations/{conv_id}/handover-status")
async def conversation_handover_status(request: Request, conv_id: str):
    org_id = await _org_filter(request)
    from fastapi.responses import JSONResponse

    async with db_session() as db:
        conv = await db.get(Conversation, conv_id)
        if not conv or conv.org_id != org_id:
            return JSONResponse({"handover": {"status": "bot"}, "pending": [], "sla_minutes": 5}, status_code=404)
        h = (conv.extra_data or {}).get("handover", {"status": "bot"})
        pending = []
        try:
            from aios.db.models import PendingAction

            pending_q = (await db.execute(select(PendingAction).where(PendingAction.org_id == org_id, PendingAction.conversation_id == conv_id, PendingAction.status == "pending"))).scalars().all()
            pending = [{"id": p.id, "tool_name": p.tool_name, "tool_args": p.tool_args, "context_summary": p.context_summary} for p in pending_q]
        except Exception:
            pass
        # SLA dinâmico por plano
        sla_minutes = 5
        try:
            from aios.config import PLANS
            org = await db.get(Organization, org_id)
            plan = (org.extra_data or {}).get("plan", "free") if org else "free"
            sla_minutes = cast(int, PLANS.get(plan, PLANS["free"]).get("sla_minutes", 5))
        except Exception:
            pass
        return JSONResponse({"handover": h, "pending": pending, "sla_minutes": sla_minutes})


@router.get("/conversations/{conv_id}/delete")
async def conversation_delete(request: Request, conv_id: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        conv = await db.get(Conversation, conv_id)
        if conv and conv.org_id == org_id:
            # delete associated messages first
            await db.execute(_sa_delete(Message).where(Message.conversation_id == conv.id))
            await db.delete(conv)
            await db.commit()
    return RedirectResponse("/dashboard/conversations", status_code=303)


@router.get("/conversations/{conv_id}", response_class=HTMLResponse)
async def conversation_detail(request: Request, conv_id: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        conv = await db.get(Conversation, conv_id)
        if not conv or conv.org_id != org_id:
            return HTMLResponse("<h2>Não encontrado</h2><a href='/dashboard/conversations'>Voltar</a>", status_code=404)
        msgs = (await db.execute(
            select(Message).where(Message.conversation_id == conv_id).order_by(Message.created_at.asc()).limit(500)
        )).scalars().all()
    return await _render("conversation_detail.html", request, title="Conversa",
                   conv=conv, messages=msgs)


def _slack_workspace_channels(connections) -> list[dict]:
    token = os.getenv("SLACK_USER_TOKEN", "")
    if not token:
        for c in connections:
            if c.channel_type == "slack" and c.is_active:
                token = (c.config or {}).get("bot_token", "")
                if token:
                    break
    if not token:
        return []
    try:
        import urllib.request

        q = urlencode({"types": "public_channel,private_channel", "limit": 200, "exclude_archived": "false"})
        req = urllib.request.Request(
            "https://slack.com/api/conversations.list?" + q,
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read())
        if not data.get("ok"):
            logger.warning("Slack channel inventory failed: %s", data.get("error"))
            return []
        return [
            {
                "id": c["id"],
                "name": c["name"],
                "archived": bool(c.get("is_archived")),
                "members": c.get("num_members", 0),
            }
            for c in sorted(data.get("channels", []), key=lambda c: c["name"])
        ]
    except Exception as exc:
        logger.warning("Slack channel inventory unavailable: %s", exc)
        return []


@router.get("/channels", response_class=HTMLResponse)
async def channel_list(request: Request, msg: str = ""):
    org_id = await _org_filter(request)
    async with db_session() as db:
        channels = (await db.execute(select(ChannelConnection).where(ChannelConnection.org_id == org_id).order_by(ChannelConnection.label.asc(), ChannelConnection.created_at.asc()))).scalars().all()
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        teams = (await db.execute(select(Team).where(Team.org_id == org_id).order_by(Team.name))).scalars().all()
    return await _render("channels.html", request, title="Canais", channels=channels, msg=msg,
                         agents=agents, teams=teams,
                         agent_names={a.id: a.name for a in agents},
                         team_names={t.id: t.name for t in teams},
                         slack_channels=_slack_workspace_channels(channels))


@router.get("/channels/new", response_class=HTMLResponse)
async def channel_new_form(request: Request):
    org_id = await _org_filter(request)
    async with db_session() as db:
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        teams = (await db.execute(select(Team).where(Team.org_id == org_id).order_by(Team.name))).scalars().all()
    return await _render("channel_form.html", request, title="Novo Canal", channel=None, agents=agents, teams=teams)


@router.get("/channels/{cid}/edit", response_class=HTMLResponse)
async def channel_edit_form(request: Request, cid: str, error: str = ""):
    org_id = await _org_filter(request)
    async with db_session() as db:
        channel = await db.get(ChannelConnection, cid)
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        teams = (await db.execute(select(Team).where(Team.org_id == org_id).order_by(Team.name))).scalars().all()
        # org check: channel.config holds provider tokens/passwords. The form
        # echoes those values back, so another org's channel must never render.
        if not channel or channel.org_id != org_id:
            return RedirectResponse("/dashboard/channels", status_code=303)
    # Form echoes config values back into inputs. Stored secrets are `enc:`
    # ciphertext; rendering that verbatim showed ciphertext as the token and
    # re-saving encrypted it a second time. Hand the template a detached
    # copy with plaintext config (never mutate/expire the DB row here).
    from types import SimpleNamespace

    from aios.core.secrets import decrypt_channel_config

    channel_view = SimpleNamespace(
        id=channel.id,
        label=channel.label,
        channel_type=channel.channel_type,
        config=decrypt_channel_config(channel.config or {}),
        agent_id=channel.agent_id,
        team_id=channel.team_id,
    )
    return await _render("channel_form.html", request, title="Editar Canal", channel=channel_view, agents=agents, teams=teams, error=error)


@router.post("/channels/{cid}/provider-toggle")
async def channel_provider_toggle(request: Request, cid: str):
    """Manual provider switch for an Evolution channel (baileys <-> meta)."""
    from aios.api.deps import get_dashboard_user
    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard/login", status_code=303)
    org_id = await _org_filter(request)
    from aios.core.secrets import decrypt_channel_config
    from aios.core.whatsapp.provider_switch import switch_channel_provider

    async with db_session() as db:
        channel = await db.get(ChannelConnection, cid)
        if not channel or channel.org_id != org_id:
            return RedirectResponse("/dashboard/channels", status_code=303)
        current = (decrypt_channel_config(channel.config or {}) if channel.config else {}).get("provider") or "baileys"
        target = "meta" if current == "baileys" else "baileys"
        res = await switch_channel_provider(channel, target)
        if res.get("ok"):
            await db.commit()
    if not res.get("ok"):
        # Keep the user where the fix lives: the channel form has the Meta
        # credentials the switch needs (and shows the reason).
        return RedirectResponse(
            f"/dashboard/channels/{cid}/edit?error={quote(res.get('message') or 'Switch falhou.')}",
            status_code=303,
        )
    # Back to the page the button was on (WhatsApp instances or channel form).
    path = urlsplit(request.headers.get("referer") or "").path
    back = path if path.startswith("/dashboard") else "/dashboard/whatsapp"
    return RedirectResponse(f"{back}?msg={quote(res.get('message') or '')}", status_code=303)


CHANNEL_CONFIG_FIELDS = {
    "evolution": ["config_evo_server", "config_evo_key", "config_evo_instance", "config_evo_provider", "config_evo_meta_token", "config_evo_meta_phone", "config_evo_meta_waba", "config_evo_meta_template", "config_evo_meta_lang"],
    "slack": ["config_slack_token", "config_slack_secret"],
    "telegram": ["config_telegram_token", "config_telegram_chat_id"],
    "email": ["config_email_imap", "config_email_smtp", "config_email_addr", "config_email_pass"],
    "voice": ["config_voice_provider", "config_voice_eleven_key", "config_voice_id", "config_voice_vapi_key", "config_voice_vapi_asst", "config_voice_vapi_phone", "config_voice_retell_key", "config_voice_retell_agent", "config_voice_tts", "config_voice_stt", "config_voice_bridge", "config_voice_from"],
}


@router.post("/channels/save", response_class=HTMLResponse)
async def channel_save(
    request: Request,
    channel_id: str = Form(""), label: str = Form(...), channel_type: str = Form(...),
    agent_id: str = Form(""), team_id: str = Form(""),
    config_evo_server: str = Form(""), config_evo_key: str = Form(""), config_evo_instance: str = Form(""),
    config_evo_provider: str = Form("baileys"),
    config_evo_meta_token: str = Form(""), config_evo_meta_phone: str = Form(""),
    config_evo_meta_waba: str = Form(""), config_evo_meta_template: str = Form(""), config_evo_meta_lang: str = Form("pt_BR"),
    config_slack_token: str = Form(""), config_slack_secret: str = Form(""),
    config_slack_channel_id: str = Form(""),
    config_telegram_token: str = Form(""), config_telegram_chat_id: str = Form(""),
    config_email_imap: str = Form(""), config_email_smtp: str = Form(""),
    config_email_addr: str = Form(""), config_email_pass: str = Form(""),
    config_voice_provider: str = Form("selfhosted"),
    config_voice_eleven_key: str = Form(""), config_voice_id: str = Form(""),
    config_voice_vapi_key: str = Form(""), config_voice_vapi_asst: str = Form(""), config_voice_vapi_phone: str = Form(""),
    config_voice_retell_key: str = Form(""), config_voice_retell_agent: str = Form(""),
    config_voice_tts: str = Form(""), config_voice_stt: str = Form(""),
    config_voice_bridge: str = Form(""), config_voice_from: str = Form(""),
):
    if channel_type == "voice" and not await _voice_allowed(await _resolve_org_id(request)):
        return HTMLResponse("<h2>Voz disponível apenas para a organização Pixor</h2>", status_code=403)
    # Both bindings may coexist (org active mode picks precedence at dispatch).
    config = {"web": {"platform": "WebSocket"}}.get(channel_type, {})
    if channel_type == "evolution":
        config = {
            "server_url": config_evo_server,
            "api_key": config_evo_key,
            "instance": config_evo_instance,
            "provider": config_evo_provider or "baileys",
        }
        if config_evo_provider == "meta":
            if config_evo_meta_token:
                config["meta_token"] = config_evo_meta_token
            if config_evo_meta_phone:
                config["meta_phone_id"] = config_evo_meta_phone
            if config_evo_meta_waba:
                config["meta_waba_id"] = config_evo_meta_waba
            if config_evo_meta_template:
                config["meta_template"] = config_evo_meta_template
                config["meta_lang"] = config_evo_meta_lang or "pt_BR"
    elif channel_type == "slack":
        config = {"bot_token": config_slack_token, "signing_secret": config_slack_secret}
        if config_slack_channel_id:
            config["slack_channel_id"] = config_slack_channel_id.strip()
    elif channel_type == "telegram":
        config = {"bot_token": config_telegram_token}
        if config_telegram_chat_id:
            config["chat_id"] = config_telegram_chat_id.strip()
    elif channel_type == "email":
        config = {"imap_server": config_email_imap, "smtp_server": config_email_smtp, "email": config_email_addr, "password": config_email_pass}
    elif channel_type == "voice":
        config = {
            "provider": config_voice_provider or "selfhosted",
            "elevenlabs_api_key": config_voice_eleven_key,
            "elevenlabs_voice_id": config_voice_id,
            "vapi_api_key": config_voice_vapi_key,
            "vapi_assistant_id": config_voice_vapi_asst,
            "vapi_phone_number_id": config_voice_vapi_phone,
            "retell_api_key": config_voice_retell_key,
            "retell_agent_id": config_voice_retell_agent,
            "tts_url": config_voice_tts,
            "stt_url": config_voice_stt,
            "bridge_url": config_voice_bridge,
            "from_number": config_voice_from,
        }

    evo_note = None
    if channel_type == "evolution" and config.get("api_key") and config.get("instance"):
        # Flipping the provider selector only changed which send path ran — the
        # Evolution instance kept its old integration. Reconcile before saving,
        # so the two sides cannot disagree.
        try:
            from aios.channels.evolution import EvolutionChannel

            from types import SimpleNamespace

            from aios.core.secrets import decrypt_channel_config as _dec

            _cfg = config or {}
            if _cfg and any(str(v).startswith("enc:") for v in _cfg.values() if isinstance(v, str)):
                _cfg = _dec(_cfg)
            _c = SimpleNamespace(config=_cfg, channel_type="evolution")
            res = await EvolutionChannel(connection=_c).reconcile_provider()
            if res.get("ok"):
                config["instance"] = res["instance"]
                evo_note = res["message"]
            else:
                return await _render(
                    "channel_form.html", request, title="Canal",
                    error=f"Evolution: {res.get('message')}", channel=None,
                )
        except Exception as e:
            return await _render(
                "channel_form.html", request, title="Canal",
                error=f"Evolution: {e}", channel=None,
            )

    from aios.core.secrets import encrypt_channel_config
    config = encrypt_channel_config(config)
    async with db_session() as db:
        if channel_id:
            ch = await db.get(ChannelConnection, channel_id)
            if ch and ch.org_id == await _resolve_org_id(request):
                ch.label = label; ch.channel_type = channel_type; ch.config = config
                ch.agent_id = agent_id or None; ch.team_id = team_id or None
        else:
            ch = ChannelConnection(
                org_id=await _resolve_org_id(request),
                label=label, channel_type=channel_type, config=config,
                agent_id=agent_id or None, team_id=team_id or None,
            )
            db.add(ch)
        await db.commit()
        if getattr(ch, "is_active", True):
            await _sync_channel_adapter(ch, True, db)
    if evo_note:
        return RedirectResponse(f"/dashboard/channels?msg={quote(evo_note)}", status_code=303)
    return RedirectResponse("/dashboard/channels", status_code=303)


@router.get("/channels/{cid}/toggle")
async def channel_toggle(request: Request, cid: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        ch = await db.get(ChannelConnection, cid)
        if ch and ch.org_id == org_id:
            ch.is_active = not ch.is_active
            await db.commit()
            # Same as the API route: flipping the flag alone left the poller
            # running or never started it.
            await _sync_channel_adapter(ch, ch.is_active, db)
    return RedirectResponse("/dashboard/channels", status_code=303)


async def _sync_channel_adapter(ch, is_active: bool, db) -> bool:
    """Start/stop the live adapter behind a channel row. Never raises."""
    try:
        from aios.config import channels_are_remote

        if channels_are_remote():
            from aios.tasks.queue import enqueue_job

            await enqueue_job(
                "aios.tasks.jobs.channel_sync_job",
                ch.id,
                is_active,
                priority="high",
            )
            return True

        from aios.channels.manager import manager as channel_mgr
        from sqlalchemy.orm import selectinload

        from aios.db.models import Agent, Team

        agent_or_team = None
        if ch.agent_id:
            agent_or_team = await db.get(Agent, ch.agent_id)
        elif ch.team_id:
            agent_or_team = await db.get(
                Team, ch.team_id, options=[selectinload(Team.agents)]
            )
        return await channel_mgr.sync(ch, is_active, agent_or_team, db)
    except Exception:
        logger.exception("channel sync failed for %s", getattr(ch, "id", "?"))
        return False


@router.get("/channels/{cid}/delete")
async def channel_delete(request: Request, cid: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        ch = await db.get(ChannelConnection, cid)
        if ch and ch.org_id == org_id:
            await _sync_channel_adapter(ch, False, db)
            await db.delete(ch)
            await db.commit()
    return RedirectResponse("/dashboard/channels", status_code=303)


# ─── Members & Invites ───

@router.get("/members", response_class=HTMLResponse)
async def member_list(request: Request):
    org_id = await _org_filter(request)
    from aios.core.limits import org_has_legacy_seats
    from aios.api.deps import get_dashboard_user
    from aios.db.models import OrganizationMembership

    async with db_session() as db:
        org = await db.get(Organization, org_id)
        users = (await db.execute(select(User).where(User.org_id == org_id).order_by(User.created_at))).scalars().all()
        invites = (await db.execute(
            select(Invitation).where(Invitation.org_id == org_id, Invitation.accepted == False).order_by(Invitation.created_at.desc())
        )).scalars().all()
        memberships = (await db.execute(select(OrganizationMembership).where(OrganizationMembership.org_id == org_id))).scalars().all()
    membership_by_user = {m.user_id: m for m in memberships}
    current_email = getattr(request.state, "user_email", "")
    current_user_id = getattr(request.state, "user_id", "")
    actor = await get_dashboard_user(request)
    is_admin = bool(actor and actor.role in ("admin", "org_admin", "superadmin"))
    return await _render(
        "members.html", request, title="Membros",
        users=users, invites=invites, current_user_email=current_email,
        current_user_id=current_user_id,
        membership_by_user=membership_by_user,
        legacy_seats_warning=org_has_legacy_seats(org),
        is_admin=is_admin,
    )


# Roles an invitation may grant. Previously `role` came straight off the form
# with no allowlist, so any member could POST role=admin, accept it from a
# second mailbox, and walk up the privilege ladder.
_INVITABLE_ROLES = {"member", "admin", "org_admin"}


@router.post("/members/invite")
async def member_invite(request: Request, email: str = Form(...), role: str = Form("member")):
    org_id = await _org_filter(request)
    if role not in _INVITABLE_ROLES:
        return RedirectResponse("/dashboard/members?error=invalid-role", status_code=303)
    from aios.api.deps import get_dashboard_user
    inviter = await get_dashboard_user(request)
    if not inviter or inviter.role not in ("admin", "org_admin", "superadmin"):
        return RedirectResponse("/dashboard/members?error=forbidden", status_code=303)
    # rate-limit invites: max 10/dia por org
    from datetime import datetime, timedelta, timezone
    async with db_session() as db:
        today = datetime.now(timezone.utc) - timedelta(hours=24)
        cnt = (await db.execute(select(func.count(Invitation.id)).where(Invitation.org_id == org_id, Invitation.created_at >= today))).scalar() or 0
        if cnt >= 10:
            return RedirectResponse("/dashboard/members?error=rate-limited", status_code=303)
        existing = (await db.execute(select(User).where(User.email == email, User.org_id == org_id))).scalar_one_or_none()
        if existing:
            return RedirectResponse("/dashboard/members?error=already-member", status_code=303)
        inv = Invitation(
            org_id=org_id, email=email.lower().strip(), role=role,
            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        )
        db.add(inv)
        await db.commit()
    return RedirectResponse("/dashboard/members", status_code=303)


@router.get("/members/invite/{inv_id}/revoke")
async def member_invite_revoke(request: Request, inv_id: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        inv = await db.get(Invitation, inv_id)
        if inv and inv.org_id == org_id:
            await db.delete(inv)
            await db.commit()
    return RedirectResponse("/dashboard/members", status_code=303)


@router.post("/members/{uid}/seat-config")
async def member_seat_config(request: Request, uid: str, allowed_models: str = Form("")):
    org_id = await _org_filter(request)
    from aios.api.deps import get_dashboard_user
    from aios.core.limits import normalize_allowed_models

    actor = await get_dashboard_user(request)
    if not actor or actor.role not in ("admin", "org_admin", "superadmin"):
        return RedirectResponse("/dashboard/members?error=forbidden", status_code=303)

    from aios.db.models import OrganizationMembership

    models = normalize_allowed_models(allowed_models)
    async with db_session() as db:
        target = await db.get(User, uid)
        if not target or target.org_id != org_id:
            return RedirectResponse("/dashboard/members?error=not-found", status_code=303)
        membership = (
            await db.execute(
                select(OrganizationMembership).where(
                    OrganizationMembership.org_id == org_id,
                    OrganizationMembership.user_id == uid,
                )
            )
        ).scalar_one_or_none()
        if membership is None:
            membership = OrganizationMembership(
                org_id=org_id, user_id=uid, role=target.role or "member"
            )
            db.add(membership)
        membership.allowed_models = models
        await db.commit()
    return RedirectResponse("/dashboard/members?saved=1", status_code=303)


@router.get("/members/{uid}/remove")
async def member_remove(request: Request, uid: str):
    org_id = await _org_filter(request)
    from aios.api.deps import get_dashboard_user

    actor = await get_dashboard_user(request)
    if not actor or actor.role not in ("admin", "org_admin", "superadmin"):
        return RedirectResponse("/dashboard/members?error=forbidden", status_code=303)
    async with db_session() as db:
        user = await db.get(User, uid)
        if user and user.org_id == org_id and user.role != "superadmin":
            await db.delete(user)
            await db.commit()
    return RedirectResponse("/dashboard/members", status_code=303)


@router.get("/invite/accept")
async def accept_invite(request: Request, token: str = ""):
    """Accept invite link from email."""
    async with db_session() as db:
        inv = (await db.execute(
            select(Invitation).where(Invitation.token == token, Invitation.accepted == False)
        )).scalar_one_or_none()
        if not inv:
            return HTMLResponse("<h2>Convite inválido ou expirado</h2><p>Este link de convite não é mais válido.</p>")

        if getattr(request.state, "user_email", None):
            # logged in — add to org, but only for the invite's own email and
            # never promote to superadmin (prevents account takeover via link).
            from aios.api.deps import get_dashboard_user
            user = await get_dashboard_user(request)
            if user:
                if user.email.lower() != inv.email.lower():
                    return HTMLResponse("<h2>Este convite é para outro e-mail</h2><p>Sai da conta e aceite-o com o endereço convidado.</p>")
                if inv.role not in _INVITABLE_ROLES:
                    return HTMLResponse("<h2>Convite inválido</h2><p>Este convite concede um papel não permitido.</p>")
                user.org_id = inv.org_id
                user.role = inv.role
                inv.accepted = True
                await db.commit()
                return RedirectResponse("/dashboard", status_code=303)

        # not logged in — redirect to register with invite details
        return RedirectResponse(f"/dashboard/register?invite={inv.token}", status_code=303)


# ─── Admin Panel (superadmin only) ───

async def _require_superadmin(request: Request):
    """Check current user is superadmin, raise 403 if not."""
    from aios.api.deps import get_dashboard_user
    user = await get_dashboard_user(request)
    if not user or user.role != "superadmin":
        from fastapi.responses import HTMLResponse
        return HTMLResponse("<h2>Acesso negado</h2><p>Privilégios de superadmin necessários.</p><a href='/dashboard'>Voltar</a>", status_code=403)
    return user


async def _runtime_operator_user(request):
    """User allowed to operate the global runtime knobs, or None.

    Superadmin, or owner of any org: the knobs are platform-wide, and on this
    single-operator deployment the org owner is the operator (prod owner role
    is "owner", not "superadmin" — gating on superadmin alone locked them out
    of their own worker concurrency control). Value is bounded 1-64 per knob
    and every save records updated_by.
    """
    from aios.api.deps import get_dashboard_user

    user = await get_dashboard_user(request)
    if not user:
        return None
    if user.role == "superadmin":
        return user
    from aios.db.models import OrganizationMembership

    async with db_session() as db:
        row = (
            await db.execute(
                select(OrganizationMembership.id).where(
                    OrganizationMembership.user_id == user.id,
                    OrganizationMembership.role == "owner",
                ).limit(1)
            )
        ).first()
    return user if row is not None else None


async def _can_operate_runtime(request) -> bool:
    return await _runtime_operator_user(request) is not None


async def _require_runtime_operator(request: Request):
    """Like _require_superadmin, but org owners may reach the Runtime page."""
    user = await _runtime_operator_user(request)
    if user:
        return user
    from fastapi.responses import HTMLResponse
    return HTMLResponse("<h2>Acesso negado</h2><p>Privilégios de superadmin ou dono de organização necessários.</p><a href='/dashboard'>Voltar</a>", status_code=403)


@router.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(request: Request):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        org_rows = (await db.execute(select(Organization).order_by(Organization.created_at.desc()))).scalars().all()
        from aios.core.limits import get_usage_summary
        # Grouped counts instead of three COUNT queries per org: the old loop was
        # 3 round-trips per row, so this page degraded linearly with tenant count.
        org_ids = [o.id for o in org_rows]
        user_counts: dict = {}
        agent_counts: dict = {}
        team_counts: dict = {}
        if org_ids:
            for oid, n in (await db.execute(
                select(User.org_id, func.count(User.id)).where(User.org_id.in_(org_ids)).group_by(User.org_id)
            )).all():
                user_counts[oid] = n
            for oid, n in (await db.execute(
                select(Agent.org_id, func.count(Agent.id)).where(Agent.org_id.in_(org_ids)).group_by(Agent.org_id)
            )).all():
                agent_counts[oid] = n
            for oid, n in (await db.execute(
                select(Team.org_id, func.count(Team.id)).where(Team.org_id.in_(org_ids)).group_by(Team.org_id)
            )).all():
                team_counts[oid] = n
        orgs_data = []
        for org in org_rows:
            usage = await get_usage_summary(org.id, db)
            orgs_data.append({
                "org": org,
                "user_count": user_counts.get(org.id, 0),
                "agent_count": agent_counts.get(org.id, 0),
                "team_count": team_counts.get(org.id, 0),
                "usage": usage,
            })
    return await _render("admin/orgs.html", request, title="Administração", orgs=orgs_data)


@router.get("/admin/runtime", response_class=HTMLResponse)
async def admin_runtime(request: Request, saved: int = 0, error: str = ""):
    denied = await _require_runtime_operator(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.core.platform_settings import RUNTIME_KNOBS, effective_knobs, get_saved_knobs

    async with db_session() as db:
        saved_knobs = await get_saved_knobs(db)
    effective = effective_knobs(saved_knobs)
    budget = None
    try:
        from aios.db.engine import check_connection_budget

        budget = await check_connection_budget(log=False)
    except Exception:
        pass
    rows = [
        {
            "key": key,
            "label": label,
            "min": low,
            "max": high,
            "default": default,
            "saved": saved_knobs.get(key),
            "effective": effective[key],
            "process": getattr(settings, key, default),
        }
        for key, (low, high, default, label) in RUNTIME_KNOBS.items()
    ]
    return await _render(
        "admin/runtime.html",
        request,
        title="Runtime",
        rows=rows,
        saved=saved,
        error=error,
        budget=budget,
    )


@router.post("/admin/runtime")
async def admin_runtime_save(request: Request):
    denied = await _require_runtime_operator(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.core.platform_settings import RUNTIME_KNOBS, save_knobs, validate_knob

    form = await request.form()
    values: dict[str, int] = {}
    for key in RUNTIME_KNOBS:
        raw = form.get(key)
        if raw is None:
            continue
        try:
            values[key] = validate_knob(key, raw)
        except ValueError as exc:
            return RedirectResponse(
                f"/dashboard/admin/runtime?error={quote(str(exc))}", status_code=303
            )
    async with db_session() as db:
        await save_knobs(db, values, updated_by=getattr(denied, "id", "") or "")
    return RedirectResponse("/dashboard/admin/runtime?saved=1", status_code=303)


@router.get("/cost-calculator", response_class=HTMLResponse)
async def admin_cost_calculator(request: Request):
    # Read-only math over public price tables: any authenticated dashboard
    # user may plan scenarios (Runtime page itself stays operator-gated).
    from aios.api.deps import get_dashboard_user

    if not await get_dashboard_user(request):
        return HTMLResponse("<h2>Acesso negado</h2><p>Login necessário.</p><a href='/dashboard/login'>Voltar</a>", status_code=403)
    from aios.core.model_select import live_price_map

    return await _render(
        "admin/cost_calculator.html",
        request,
        title="Calculadora de custos",
        models=sorted((await live_price_map()).keys()),
    )


@router.get("/cost-estimate")
async def admin_cost_estimate(request: Request):
    """JSON scenario estimate for the cost calculator (read-only, no mutation)."""
    from aios.api.deps import get_dashboard_user

    if not await get_dashboard_user(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    from aios.core.cost_estimator import estimate_from_query
    from aios.core.model_select import live_price_map

    try:
        result = estimate_from_query(request.query_params, prices=await live_price_map())
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse(result)


@router.get("/admin/cost-calculator")
async def admin_cost_calculator_legacy(request: Request):
    """Calculator moved out of /admin — keep old links/bookmarks working."""
    return RedirectResponse("/dashboard/cost-calculator", status_code=302)


@router.get("/admin/cost-estimate")
async def admin_cost_estimate_legacy(request: Request):
    qs = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"/dashboard/cost-estimate{qs}", status_code=302)


_SCENARIO_LIMIT = 20
_SCENARIO_PARAM_KEYS = {
    "clients", "msgs_per_client", "followup_pct", "marketing_pct",
    "calls_per_turn", "input_tokens", "output_tokens", "base_model",
    "thinking_model", "thinking_share", "wa_provider", "overhead_pct",
    "employees", "monthly_wage_brl", "wage_multiplier",
}


async def _org_scenarios(org_id: str) -> tuple[object | None, list]:
    async with db_session() as db:
        org = await db.get(Organization, org_id)
    if org is None:
        return None, []
    return org, list((org.extra_data or {}).get("cost_scenarios") or [])


async def _store_org_scenarios(org, scenarios: list) -> None:
    org.extra_data = {**(org.extra_data or {}), "cost_scenarios": scenarios}
    async with db_session() as db:
        merged = await db.get(Organization, org.id)
        merged.extra_data = org.extra_data
        await db.commit()


@router.get("/cost-scenarios")
async def cost_scenarios_list(request: Request):
    """Saved calculator scenarios for the current org (extra_data store)."""
    from aios.api.deps import get_dashboard_user

    if not await get_dashboard_user(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    _, scenarios = await _org_scenarios(await _org_filter(request))
    return JSONResponse({"scenarios": scenarios})


@router.post("/cost-scenarios")
async def cost_scenarios_save(request: Request):
    """Save/replace a named scenario for the current org (cap 20)."""
    from aios.api.deps import get_dashboard_user

    if not await get_dashboard_user(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    name = str(body.get("name") or "").strip()[:80]
    if not name:
        return JSONResponse({"error": "name is required"}, status_code=400)
    params = {
        k: str(v) for k, v in (body.get("params") or {}).items()
        if k in _SCENARIO_PARAM_KEYS
    }
    from aios.core.cost_estimator import estimate_from_query
    from aios.core.model_select import live_price_map

    try:
        # validate scenario actually estimates (against the live price map)
        estimate_from_query(params, prices=await live_price_map())
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    org, scenarios = await _org_scenarios(await _org_filter(request))
    if org is None:
        return JSONResponse({"error": "org not found"}, status_code=404)
    existing = [s for s in scenarios if s.get("name") != name]
    if len(existing) >= _SCENARIO_LIMIT:
        return JSONResponse({"error": f"scenario limit ({_SCENARIO_LIMIT}) reached"}, status_code=400)
    existing.append({
        "name": name,
        "params": params,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    await _store_org_scenarios(org, existing)
    return JSONResponse({"ok": True, "scenarios": existing})


@router.post("/cost-scenarios/delete")
async def cost_scenarios_delete(request: Request):
    """Delete a saved scenario by name for the current org."""
    from aios.api.deps import get_dashboard_user

    if not await get_dashboard_user(request):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    name = str(body.get("name") or "").strip()
    org, scenarios = await _org_scenarios(await _org_filter(request))
    if org is None:
        return JSONResponse({"error": "org not found"}, status_code=404)
    remaining = [s for s in scenarios if s.get("name") != name]
    await _store_org_scenarios(org, remaining)
    return JSONResponse({"ok": True, "scenarios": remaining})


@router.get("/admin/orgs/{oid}", response_class=HTMLResponse)
async def admin_org_detail(request: Request, oid: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        org = await db.get(Organization, oid)
        if not org:
            return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)
        users = (await db.execute(select(User).where(User.org_id == oid).order_by(User.created_at))).scalars().all()
        agents = (await db.execute(select(Agent).where(Agent.org_id == oid).order_by(Agent.name))).scalars().all()
        teams = (await db.execute(select(Team).where(Team.org_id == oid).order_by(Team.name))).scalars().all()
        channels = (await db.execute(select(ChannelConnection).where(ChannelConnection.org_id == oid))).scalars().all()
    return await _render("admin/org_detail.html", request, title=org.name, org=org, users=users, agents=agents, teams=teams, channels=channels)


@router.get("/admin/orgs/{oid}/suspend")
async def admin_org_suspend(request: Request, oid: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        org = await db.get(Organization, oid)
        if org:
            org.is_active = False
            await db.commit()
    return RedirectResponse("/dashboard/admin", status_code=303)


@router.get("/admin/orgs/{oid}/unsuspend")
async def admin_org_unsuspend(request: Request, oid: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        org = await db.get(Organization, oid)
        if org:
            org.is_active = True
            await db.commit()
    return RedirectResponse("/dashboard/admin", status_code=303)


@router.get("/admin/orgs/{oid}/white-label-toggle")
async def admin_org_white_label_toggle(request: Request, oid: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        org = await db.get(Organization, oid)
        if org:
            org.white_label = not bool(org.white_label)
            await db.commit()
    return RedirectResponse(f"/dashboard/admin/orgs/{oid}", status_code=303)


@router.post("/admin/orgs/{oid}/custom-domain")
async def admin_org_custom_domain(request: Request, oid: str, custom_domain: str = Form("")):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        org = await db.get(Organization, oid)
        if org:
            org.custom_domain = (custom_domain or "").strip().lower() or None
            try:
                await db.commit()
            except _IntegrityError:
                await db.rollback()
    return RedirectResponse(f"/dashboard/admin/orgs/{oid}", status_code=303)


@router.get("/admin/orgs/{oid}/custom-domain")
async def admin_org_custom_domain_clear(request: Request, oid: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        org = await db.get(Organization, oid)
        if org:
            org.custom_domain = None
            await db.commit()
    return RedirectResponse(f"/dashboard/admin/orgs/{oid}", status_code=303)


@router.get("/admin/orgs/{oid}/users/{uid}/remove")
async def admin_remove_user(request: Request, oid: str, uid: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    async with db_session() as db:
        user = await db.get(User, uid)
        if user and user.org_id == oid and user.role != "superadmin":
            await db.delete(user)
            await db.commit()
    return RedirectResponse(f"/dashboard/admin/orgs/{oid}", status_code=303)


# ─── Fleet management ───

@router.get("/admin/fleet", response_class=HTMLResponse)
async def admin_fleet(request: Request):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.db.models import RemoteInstance
    async with db_session() as db:
        instances = (await db.execute(select(RemoteInstance).order_by(RemoteInstance.name))).scalars().all()
    return await _render("admin/fleet.html", request, title="Frota de Clientes", instances=instances)


@router.post("/admin/fleet/add")
async def admin_fleet_add(
    request: Request,
    name: str = Form(...), base_url: str = Form(...),
    api_key: str = Form(""), client_org_id: str = Form(""),
):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.db.models import RemoteInstance
    async with db_session() as db:
        inst = RemoteInstance(
            org_id=await _org_filter(request),
            name=name, base_url=base_url.rstrip("/"),
            api_key=api_key, client_org_id=client_org_id,
            extra_data={},
        )
        db.add(inst)
        await db.flush()
        # test connectivity
        try:
            import httpx
            headers = {}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{base_url}/api/admin/health", headers=headers)
                if resp.status_code == 200:
                    inst.extra_data["health"] = resp.json()
                    inst.is_active = True
        except Exception as e:
            logger.exception("Fleet health check failed")
            inst.extra_data.setdefault("errors", []).append(str(e))
        await db.commit()
    return RedirectResponse("/dashboard/admin/fleet", status_code=303)


@router.get("/admin/fleet/{fid}", response_class=HTMLResponse)
async def admin_fleet_view(request: Request, fid: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.db.models import RemoteInstance
    async with db_session() as db:
        inst = await db.get(RemoteInstance, fid)
        if not inst:
            return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)

        # proxy to client instance for live data
        agents = []
        teams = []
        conversations: list = []
        health = inst.extra_data.get("health", {})
        try:
            import httpx
            headers = {}
            if inst.api_key:
                headers["Authorization"] = f"Bearer {inst.api_key}"
            async with httpx.AsyncClient(timeout=15) as client:
                health_resp = await client.get(f"{inst.base_url}/api/admin/health", headers=headers)
                if health_resp.status_code == 200:
                    health = health_resp.json()
                    inst.extra_data["health"] = health
                    await db.commit()

                agents_resp = await client.get(f"{inst.base_url}/api/agents", headers=headers)
                if agents_resp.status_code == 200:
                    agents = agents_resp.json()

                teams_resp = await client.get(f"{inst.base_url}/api/teams", headers=headers)
                if teams_resp.status_code == 200:
                    teams = teams_resp.json()
        except Exception as e:
            logger.exception("Fleet proxy request failed")
            inst.extra_data["error"] = str(e)

    return await _render("admin/client_view.html", request, title=inst.name,
                   instance=inst, agents=agents, teams=teams,
                   conversations=conversations, health=health)


@router.get("/admin/fleet/{fid}/open")
async def admin_fleet_open(request: Request, fid: str):
    # This route had no request param and no superadmin gate, so any
    # authenticated member of any org could redirect to a customer's internal
    # base_url and read their infrastructure topology.
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.db.models import RemoteInstance
    async with db_session() as db:
        inst = await db.get(RemoteInstance, fid)
        if not inst:
            return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)
    from fastapi.responses import RedirectResponse
    return RedirectResponse(inst.base_url)


@router.get("/admin/fleet/{fid}/remove")
async def admin_fleet_remove(request: Request, fid: str):
    # Unauthenticated by role: this deleted any RemoteInstance by id, taking
    # another tenant's fleet entry and its api_key with it. Every sibling admin
    # route calls _require_superadmin; these two did not.
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.db.models import RemoteInstance
    async with db_session() as db:
        inst = await db.get(RemoteInstance, fid)
        if inst:
            await db.delete(inst)
            await db.commit()
    return RedirectResponse("/dashboard/admin/fleet", status_code=303)


# ─── Dead Letter Queue Admin ───

@router.get("/admin/dlq", response_class=HTMLResponse)
async def admin_dlq(request: Request, limit: int = 50, org_filter: str = ""):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.core.dead_letter import list_dlq
    entries = await list_dlq(limit)
    if org_filter:
        entries = [e for e in entries if e.get("org_id") == org_filter]
    from aios.db.models import Organization
    async with db_session() as db:
        orgs = (await db.execute(select(Organization).order_by(Organization.name))).scalars().all()
    return await _render("admin/dlq.html", request, title="Dead Letter Queue", entries=entries, orgs=orgs, org_filter=org_filter, limit=limit)


@router.post("/admin/dlq/{entry_id}/retry")
async def admin_dlq_retry(request: Request, entry_id: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.core.dead_letter import retry_dlq
    result = await retry_dlq(entry_id)
    if not result["ok"]:
        return HTMLResponse("Entrada não encontrada", status_code=404)
    return RedirectResponse("/dashboard/admin/dlq", status_code=303)


@router.post("/admin/dlq/{entry_id}/delete")
async def admin_dlq_delete(request: Request, entry_id: str):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    from aios.db.models import DeadLetter
    async with db_session() as db:
        entry = await db.get(DeadLetter, entry_id)
        if entry:
            await db.delete(entry)
            await db.commit()
    return RedirectResponse("/dashboard/admin/dlq", status_code=303)


# ─── Backup & Restore (superadmin) ───

async def _list_backups() -> list[dict]:
    """List backup files from local /data/backups and S3 if configured."""
    import os
    import subprocess
    backups = []
    backup_dir = Path("/data/backups")
    if backup_dir.exists():
        for f in sorted(backup_dir.glob("aios_*.sql.gz"), reverse=True):
            stat = f.stat()
            backups.append({
                "name": f.name,
                "path": str(f),
                "size": stat.st_size,
                "size_human": _human_size(stat.st_size),
                "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                "source": "local",
            })
    # S3 list if bucket configured
    bucket = os.getenv("AIOS_S3_BUCKET")
    if bucket and shutil.which("aws"):
        try:
            result = subprocess.run(
                ["aws", "s3", "ls", f"s3://{bucket}/backups/", "--recursive"],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                for line in result.stdout.strip().split("\n"):
                    if not line.strip() or not line.endswith(".sql.gz"):
                        continue
                    parts = line.split()
                    if len(parts) >= 4:
                        date_str, time_str, size_str, *name_parts = parts
                        name = " ".join(name_parts)
                        dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                        backups.append({
                            "name": name.split("/")[-1],
                            "path": f"s3://{bucket}/backups/{name}",
                            "size": int(size_str),
                            "size_human": _human_size(int(size_str)),
                            "mtime": dt.isoformat(),
                            "source": "s3",
                        })
        except Exception:
            pass
    # Dedupe by name, prefer local
    seen = set()
    unique = []
    for b in sorted(backups, key=lambda x: (x["source"] != "local", x["mtime"]), reverse=True):
        if b["name"] not in seen:
            seen.add(b["name"])
            unique.append(b)
    return unique[:50]


def _human_size(size: float) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


async def _check_s3_versioning(bucket: str) -> bool:
    """Check if S3 bucket has versioning enabled."""
    import subprocess
    try:
        result = subprocess.run(
            ["aws", "s3api", "get-bucket-versioning", "--bucket", bucket],
            capture_output=True, text=True, timeout=15
        )
        return '"Status"[[:space:]]*:[[:space:]]*"Enabled"' in result.stdout
    except Exception:
        return False


def _restore_backup_dump(local_path: Path, database_url: str, timeout: int = 600) -> tuple[int, str, str]:
    """Restore a gzip-compressed plain SQL dump without invoking a shell."""
    database_url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    decompressor = subprocess.Popen(
        ["gzip", "-dc", "--", str(local_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    restore = None
    try:
        assert decompressor.stdout is not None
        restore = subprocess.Popen(
            ["psql", database_url],
            stdin=decompressor.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        decompressor.stdout.close()
        stdout, stderr = restore.communicate(timeout=timeout)
        gzip_status = decompressor.wait(timeout=10)
        error = stderr.decode(errors="replace")
        if restore.returncode == 0 and gzip_status != 0:
            return 1, stdout.decode(errors="replace"), "Could not decompress backup"
        return restore.returncode or 0, stdout.decode(errors="replace"), error
    except subprocess.TimeoutExpired:
        if restore is not None:
            restore.kill()
            restore.communicate()
        decompressor.kill()
        decompressor.wait()
        return 124, "", "Restore timed out"
    finally:
        if restore is not None and restore.poll() is None:
            restore.kill()
            restore.wait()
        if decompressor.poll() is None:
            decompressor.kill()
            decompressor.wait()


@router.get("/admin/backup", response_class=HTMLResponse)
async def admin_backup_page(request: Request):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    backups = await _list_backups()
    bucket = os.getenv("AIOS_S3_BUCKET")
    s3_versioning = False
    if bucket:
        s3_versioning = await _check_s3_versioning(bucket)
    return await _render("admin/backup.html", request, title="Backup & Restore",
                       backups=backups, s3_bucket=bucket, s3_versioning=s3_versioning)


@router.post("/admin/backup")
async def admin_backup_now(request: Request):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    import subprocess
    import pathlib
    candidates = [
        pathlib.Path(__file__).resolve().parents[2] / "deploy" / "backup.sh",
        pathlib.Path("/app/deploy/backup.sh"),
        pathlib.Path("deploy/backup.sh"),
    ]
    script = next((p for p in candidates if p.exists()), None)
    if not script:
        return JSONResponse({"ok": False, "error": "backup.sh not found"}, status_code=404)
    try:
        proc = await asyncio.to_thread(
            subprocess.run, ["bash", str(script)], capture_output=True, text=True, timeout=600
        )
        if proc.returncode == 0:
            return JSONResponse({"ok": True, "output": proc.stdout[-1000:]})
        else:
            return JSONResponse({"ok": False, "error": proc.stderr[-1000:] or proc.stdout[-1000:]}, status_code=500)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.post("/admin/backup/restore")
async def admin_backup_restore(request: Request, backup_name: str = Form(...), confirm: str = Form("")):
    denied = await _require_superadmin(request)
    if denied and isinstance(denied, HTMLResponse):
        return denied
    if confirm != "confirm":
        return JSONResponse({"ok": False, "error": "Confirmação necessária: envie confirm=confirm"}, status_code=400)
    backups = await _list_backups()
    backup = next((b for b in backups if b["name"] == backup_name), None)
    if not backup:
        return JSONResponse({"ok": False, "error": "Backup não encontrado"}, status_code=404)
    
    # Download from S3 if needed
    local_path = Path("/data/backups") / backup_name
    if backup["source"] == "s3" and shutil.which("aws"):
        bucket = os.getenv("AIOS_S3_BUCKET")
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                ["aws", "s3", "cp", f"s3://{bucket}/backups/{backup_name}", str(local_path)],
                capture_output=True, text=True, timeout=300
            )
            if proc.returncode != 0:
                return JSONResponse({"ok": False, "error": f"S3 download failed: {proc.stderr}"}, status_code=500)
        except Exception as e:
            return JSONResponse({"ok": False, "error": f"S3 download error: {e}"}, status_code=500)
    elif backup["source"] == "s3":
        return JSONResponse({"ok": False, "error": "aws cli não disponível para download do S3"}, status_code=500)
    
    # Restore a gzip-compressed plain SQL dump (mock if pg tools are unavailable).
    pgurl = os.getenv("AIOS_DATABASE_URL", "postgresql://aios:aios@postgres:5432/aios")
    try:
        if shutil.which("psql") and shutil.which("gzip"):
            proc = await asyncio.to_thread(
                _restore_backup_dump, local_path, pgurl, 600
            )
            returncode, stdout, stderr = proc
            if returncode == 0:
                return JSONResponse({"ok": True, "message": f"Restaurado {backup_name} via psql"})
            else:
                return JSONResponse({"ok": False, "error": f"psql restore failed: {stderr or stdout}"}, status_code=500)
        else:
            # Mock restore for test environments
            return JSONResponse({"ok": True, "message": f"Mock restore de {backup_name} OK (pg_restore não disponível)"})
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Restore error: {e}"}, status_code=500)


# ─── Billing page ───

def _billing_surface_enabled() -> bool:
    return bool(settings.billing_enabled)


@router.get("/billing", response_class=HTMLResponse)
async def billing_page(request: Request):
    if not _billing_surface_enabled():
        raise HTTPException(404, "Not found")
    from aios.config import PLANS
    org_id = await _org_filter(request)
    async with db_session() as db:
        org = await db.get(Organization, org_id)
        agent_count = (await db.execute(select(func.count(Agent.id)).where(Agent.org_id == org_id))).scalar() or 0
        team_count = (await db.execute(select(func.count(Team.id)).where(Team.org_id == org_id))).scalar() or 0
    # Pixor owner org is always Ilimitado — read path must not trust a stale
    # extra_data.plan (before_flush only fires on ORM writes).
    current_plan = "unlimited" if org and is_pixor_slug(org.slug) else ((org.extra_data or {}).get("plan", "free") if org else "free")
    plan_limits = PLANS.get(current_plan, PLANS["free"])

    from aios.core.limits import (
        get_usage_summary, get_monthly_usage, get_agent_usage_breakdown, get_team_usage_breakdown,
    )
    async with db_session() as db:
        usage = await get_usage_summary(org_id, db)
        monthly = await get_monthly_usage(org_id, db)
        agent_breakdown = await get_agent_usage_breakdown(org_id, db)
        team_usage = await get_team_usage_breakdown(org_id, db)
        # model breakdown inline
        from sqlalchemy import select as _select
        from aios.db.models import AgentMetric, Agent as _Agent

        rows = (await db.execute(_select(AgentMetric).where(AgentMetric.org_id == org_id).order_by(AgentMetric.hour.desc()).limit(200))).scalars().all()
        model_map: dict = {}
        if rows:
            aids = list({r.agent_id for r in rows})
            agents_q = (await db.execute(_select(_Agent).where(_Agent.id.in_(aids)))).scalars().all()
            amap = {a.id: a.llm_config.get("model", "openai/gpt-4o-mini") for a in agents_q}
            for r in rows:
                m = amap.get(r.agent_id, "unknown")
                model_map.setdefault(m, {"model": m, "tokens": 0, "cost": 0})
                model_map[m]["tokens"] += r.tokens
                from aios.core.tracing import estimate_cost

                model_map[m]["cost"] += estimate_cost(m, r.tokens)
            for v in model_map.values():
                v["cost"] = round(v["cost"], 4)
        model_breakdown = sorted(model_map.values(), key=lambda x: x["tokens"], reverse=True)
        # budgets
        from aios.db.models import Budget as _Budget

        budgets = (await db.execute(_select(_Budget).where(_Budget.org_id == org_id).order_by(_Budget.created_at.desc()))).scalars().all()
        # forecast para orçamento principal (primeiro operation ou maior amount)
        budget_forecast = None
        try:
            op_b = next((b for b in budgets if b.type == "operation"), budgets[0] if budgets else None)
            if op_b:
                daily_brl = (monthly.get("avg_daily_cost", 0) * 5.5) or 1
                spent_brl = monthly.get("total_cost", 0) * 5.5
                remaining = max(op_b.amount_brl - spent_brl, 0)
                days_left = int(remaining / daily_brl) if daily_brl > 0 else 999
                from datetime import date, timedelta as _td

                date_end = (date.today() + _td(days=days_left)).isoformat() if days_left < 999 else None
                budget_forecast = {"budget": op_b, "spent_brl": round(spent_brl, 2), "daily_burn_brl": round(daily_brl, 2), "remaining_brl": round(remaining, 2), "days_left": days_left, "date_end": date_end}
        except Exception:
            budget_forecast = None
    daily_msgs = usage["messages_today"]

    stripe_prices = {}
    from aios.config import settings
    if settings.stripe_price_starter:
        stripe_prices["starter"] = settings.stripe_price_starter
    if settings.stripe_price_pro:
        stripe_prices["pro"] = settings.stripe_price_pro

    return await _render("billing.html", request, title="Cobrança",
                   current_plan=current_plan, plan_limits=plan_limits,
                   agent_count=agent_count, team_count=team_count,
                   daily_msgs=daily_msgs, monthly=monthly, agent_breakdown=agent_breakdown, model_breakdown=model_breakdown, plans=PLANS,
                   team_usage=team_usage,
                   org_id=org_id, stripe_prices=json.dumps(stripe_prices),
                   subscription_id=org.extra_data.get("stripe_subscription_id") if org else None,
                   budgets=budgets, budget_forecast=budget_forecast)


@router.get("/promptlab", response_class=HTMLResponse)
async def promptlab_page(request: Request):
    return await _render("promptlab.html", request, title="PromptLab")


# ─── Agent Sandbox (chat playground) ───

@router.get("/sandbox", response_class=HTMLResponse)
async def sandbox_page(request: Request):
    org_id = await _org_filter(request)
    async with db_session() as db:
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id, Agent.status == "active").order_by(Agent.name))).scalars().all()
    return await _render("sandbox.html", request, title="Sandbox de Agentes", agents=agents)


@router.post("/sandbox/chat")
async def sandbox_chat(
    request: Request,
    agent_id: str = Form(...),
    message: str = Form(...),
    conversation_id: str = Form(""),
):
    """Streaming proxy: agent_id + message → SSE stream of tokens."""
    from aios.core.agent import AgentRuntime

    async def sse_stream():
        org_id = await _org_filter(request)
        async with db_session() as db:
            agent = await db.get(Agent, agent_id)
            if not agent or agent.org_id != org_id:
                yield "data: " + json.dumps({"error": "Agente não encontrado"}) + "\n\n"
                return

            import uuid
            cid = conversation_id or f"sandbox_{uuid.uuid4().hex[:12]}"
            runtime = AgentRuntime(agent)
            yield "data: " + json.dumps({"conversation_id": cid}) + "\n\n"

            from aios.core.tracing import current_trace_id
            tid = current_trace_id()
            if tid:
                yield "data: " + json.dumps({"type": "trace", "trace_id": tid}) + "\n\n"
            async for event in runtime.run_stream(cid, message, db):
                if event["type"] == "token":
                    yield "data: " + json.dumps({"type": "token", "content": event["content"]}) + "\n\n"
                elif event["type"] == "error":
                    yield "data: " + json.dumps({"type": "error", "error": event.get("error", "")}) + "\n\n"
                elif event["type"] == "tool_call":
                    yield "data: " + json.dumps({"type": "tool_call", "tool_calls": event["tool_calls"]}) + "\n\n"
                elif event["type"] == "done":
                    tid2 = current_trace_id()
                    yield "data: " + json.dumps({"type": "done", "trace_id": tid2}) + "\n\n"

    return StreamingResponse(sse_stream(), media_type="text/event-stream")


# ─── Files page ───

@router.get("/files", response_class=HTMLResponse)
async def files_list(request: Request):
    org_id = await _org_filter(request)
    from aios.core.storage import list_artifacts
    async with db_session() as db:
        artifacts = await list_artifacts(db, org_id)
    return await _render("files.html", request, title="Arquivos", artifacts=artifacts)


@router.post("/files/upload")
async def files_upload(request: Request):
    org_id = await _org_filter(request)
    from aios.core.storage import save_artifact
    from aios.core.file_validation import validate_file
    form = await request.form()
    file_field = ffile(form, "file")
    if not file_field:
        return RedirectResponse("/dashboard/files", status_code=303)

    content = await file_field.read()
    description = fstr(form, "description")

    valid, content_type = validate_file(file_field.filename or "file", bytes(content))
    if not valid:
        return HTMLResponse(f"<h2>Arquivo inválido</h2><p>{content_type}</p><a href='/dashboard/files'>Voltar</a>", status_code=400)

    async with db_session() as db:
        await save_artifact(
            db=db, org_id=org_id,
            filename=file_field.filename or "file",
            content=bytes(content),
            content_type=content_type,
            description=description,
        )
    return RedirectResponse("/dashboard/files", status_code=303)


@router.get("/files/{art_id}/view", response_class=HTMLResponse)
async def files_view(request: Request, art_id: str):
    org_id = await _org_filter(request)
    from aios.core.storage import read_artifact_text
    from aios.db.models import Artifact
    async with db_session() as db:
        art = await db.get(Artifact, art_id)
        if not art or art.org_id != org_id:
            return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)
        text = await read_artifact_text(art_id, db, max_chars=100000)
    return await _render("file_view.html", request, title=art.filename, artifact=art, content=text)


# ─── IDE Lab (Monaco + Tool Runner + Traces) ───

@router.get("/lab", response_class=HTMLResponse)
async def lab_page(request: Request):
    from aios.api.deps import get_dashboard_user
    user = await get_dashboard_user(request)
    can_run_tools = bool(user and getattr(user, "role", None) in _DASHBOARD_TOOL_RUN_ROLES)
    org_id = await _org_filter(request)
    async with db_session() as db:
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.name))).scalars().all()
        artifacts = await __import__("aios.core.storage", fromlist=["list_artifacts"]).list_artifacts(db, org_id)  # type: ignore
        from aios.db.models import Workflow
        wfs = (await db.execute(select(Workflow).where(Workflow.org_id == org_id).order_by(Workflow.created_at.desc()).limit(50))).scalars().all()
    from aios.tools.registry import TOOL_REGISTRY
    tools = [{"name": k, "desc": v.get("description", ""), "schema": v.get("input_schema", {})} for k, v in TOOL_REGISTRY.items()]
    if not tools:
        tools = [
            {"name": "calculator", "desc": "Expressões matemáticas", "schema": {"expression": "string"}},
            {"name": "web_search", "desc": "Buscar na web", "schema": {"query": "string"}},
            {"name": "http_get", "desc": "Buscar URLs HTTPS", "schema": {"url": "string"}},
            {"name": "current_datetime", "desc": "Hora atual", "schema": {"timezone": "string"}},
            {"name": "send_email", "desc": "Enviar e-mail", "schema": {"to": "string", "subject": "string", "body": "string"}},
            {"name": "read_file", "desc": "Ler arquivo por ID", "schema": {"artifact_id": "string"}},
        ]
    return await _render("lab.html", request, title="Lab — IDE leve", agents=agents, tools=tools, artifacts=artifacts, workflows=wfs, can_run_tools=can_run_tools)


_DASHBOARD_TOOL_RUN_ROLES = {"admin", "owner", "founder", "superadmin"}


@router.post("/lab/tool-run")
async def lab_tool_run(request: Request):
    from fastapi.responses import JSONResponse
    import json as _json
    try:
        body = await request.json()
    except Exception:
        form = await request.form()
        body = dict(form)
    tool_name = (body.get("tool") or body.get("tool_name") or "").strip()
    raw_args = body.get("args") or body.get("arguments") or "{}"
    if isinstance(raw_args, dict):
        raw_args = _json.dumps(raw_args)
    if not tool_name:
        return JSONResponse({"error": "tool required"}, status_code=400)
    from aios.core.tools import ToolEngine
    from aios.tools.registry import TOOL_REGISTRY
    if tool_name not in TOOL_REGISTRY:
        return JSONResponse({"error": f"tool '{tool_name}' not registered"}, status_code=404)
    from aios.api.deps import get_dashboard_user
    user = await get_dashboard_user(request)
    if not user or getattr(user, "role", None) not in _DASHBOARD_TOOL_RUN_ROLES:
        return JSONResponse(
            {"ok": False, "tool": tool_name, "error": "admin role required for tool execution", "fail_closed": True},
            status_code=403,
        )
    actor = await _dashboard_tool_actor_context(request)
    if actor.get("_unresolved"):
        return JSONResponse(
            {"ok": False, "tool": tool_name, "error": "actor identity unresolved; tool execution fail-closed", "fail_closed": True},
            status_code=403,
        )
    actor.pop("_unresolved", None)
    org_id = await _resolve_org_id(request)
    try:
        parsed_args = _json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        if not isinstance(parsed_args, dict):
            raise ValueError("args must be an object")
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "HITL: invalid arguments", "requires_approval": True}, status_code=403)
    from aios.api.tools import _direct_tool_hitl_reason

    try:
        async with db_session() as db:
            reason = await _direct_tool_hitl_reason(db, user, org_id, tool_name, parsed_args)
    except Exception:
        reason = "org policy unavailable"
    if reason:
        return JSONResponse({"ok": False, "error": f"HITL: {reason}", "requires_approval": True}, status_code=403)
    eng = ToolEngine([tool_name], org_id=org_id, **actor)
    try:
        out = await eng.execute(tool_name, raw_args if isinstance(raw_args, str) else _json.dumps(raw_args))
        return JSONResponse({"ok": True, "tool": tool_name, "output": out})
    except Exception:
        logger.exception("Lab tool run failed org=%s tool=%s", org_id, tool_name)
        return JSONResponse({"ok": False, "tool": tool_name, "error": "Tool execution failed"}, status_code=200)


@router.get("/lab/traces/{trace_id}")
async def lab_trace_proxy(request: Request, trace_id: str):
    from fastapi.responses import JSONResponse
    from aios.core.tracing import TRACES, get_trace_scoped

    org_id = await _org_filter(request)

    def _recent():
        out = []
        for k, v in list(TRACES.items())[-30:]:
            if v.org_id and v.org_id != org_id:
                continue
            out.append({"key": k, "trace_id": v.trace_id, "span_type": v.span_type, "model": v.model, "duration_ms": round((v.end - v.start)*1000,1) if v.end else 0})
        return out

    if trace_id == "recent":
        return JSONResponse({"trace_id": "recent", "spans": [], "recent": _recent()})
    spans = get_trace_scoped(trace_id, org_id)
    if spans is None:
        return JSONResponse({"trace_id": trace_id, "spans": [], "recent": _recent()})
    if not spans:
        return JSONResponse({"trace_id": trace_id, "spans": [], "recent": _recent()})
    return JSONResponse({"trace_id": trace_id, "spans": spans})


@router.get("/lab/workflows")
async def lab_workflows(request: Request):
    org_id = await _org_filter(request)
    from fastapi.responses import JSONResponse
    from aios.db.models import Workflow
    async with db_session() as db:
        wfs = (await db.execute(select(Workflow).where(Workflow.org_id == org_id).order_by(Workflow.created_at.desc()))).scalars().all()
        return JSONResponse([{"id": w.id, "name": w.name, "status": w.status, "timeout_seconds": w.timeout_seconds} for w in wfs])


@router.post("/lab/workflows")
async def lab_workflow_create(request: Request):
    org_id = await _org_filter(request)
    from fastapi.responses import JSONResponse
    from aios.db.models import Workflow
    form = await request.form()
    name = form.get("name") or "Workflow"
    desc = form.get("description") or ""
    async with db_session() as db:
        wf = Workflow(org_id=org_id, name=name, description=desc)
        db.add(wf)
        await db.commit()
        await db.refresh(wf)
        return JSONResponse({"id": wf.id, "name": wf.name})
    return JSONResponse({"ok": True})


@router.get("/lab/agents/{agent_id}/versions")
async def lab_agent_versions(request: Request, agent_id: str):
    org_id = await _org_filter(request)
    from fastapi.responses import JSONResponse
    from aios.db.models import Agent, AgentVersion
    async with db_session() as db:
        ag = await db.get(Agent, agent_id)
        if not ag or ag.org_id != org_id:
            return JSONResponse({"error": "not found"}, status_code=404)
        vers = (await db.execute(select(AgentVersion).where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.version.desc()).limit(20))).scalars().all()
        return JSONResponse([{"id": v.id, "version": v.version, "name": v.name, "change_note": v.change_note, "created_at": str(v.created_at)} for v in vers])


@router.post("/lab/agents/{agent_id}/publish")
async def lab_agent_publish(request: Request, agent_id: str):
    org_id = await _org_filter(request)
    from fastapi.responses import JSONResponse
    from aios.db.models import Agent, AgentVersion, Dataset, EvalRun
    from sqlalchemy import func as _func, select
    import json
    import time

    form = await request.form()
    note = form.get("note") or ""
    judge_model = fstr(form, "judge_model", "openai/gpt-4o-mini")

    async with db_session() as db:
        ag = await db.get(Agent, agent_id)
        if not ag or ag.org_id != org_id:
            return JSONResponse({"error": "not found"}, status_code=404)
        max_v = (await db.execute(select(_func.max(AgentVersion.version)).where(AgentVersion.agent_id == agent_id))).scalar() or 0
        v = AgentVersion(agent_id=ag.id, org_id=org_id, version=max_v + 1, name=ag.name, system_prompt=ag.system_prompt, llm_config=dict(ag.llm_config or {}), tools=list(ag.tools or []), memory_config=dict(ag.memory_config or {}), governance_config=dict(ag.governance_config or {}), agent_type=ag.agent_type, change_note=note)
        db.add(v)
        await db.commit()

        # avaliação real: se dataset existe, roda eval com juiz gpt-4o-mini
        ds = (await db.execute(select(Dataset).where(Dataset.agent_id == agent_id).limit(1))).scalars().first()
        eval_triggered = False
        eval_results = []
        avg_score = 0.0

        if ds and ds.cases:
            eval_triggered = True
            from aios.core.agent import AgentRuntime
            from aios.core.providers import get_provider

            runtime = AgentRuntime(ag)
            results = []
            cases = ds.cases[:20]  # limite 20 casos

            for eval_case in cases:
                start = time.time()
                inp = eval_case.get("input", "") if isinstance(eval_case, dict) else str(eval_case)
                expected = eval_case.get("expected") if isinstance(eval_case, dict) else None
                try:
                    out = await runtime.run(f"eval_{agent_id}", inp, db)
                except Exception as e:
                    out = f"ERROR: {e}"
                latency = int((time.time() - start) * 1000)

                score = None
                if expected:
                    try:
                        judge = get_provider(judge_model)
                        resp = await judge.chat_retry(
                            messages=[
                                {
                                    "role": "system",
                                    "content": 'Score 0-1 whether output matches expected. Return JSON {"score":0.0-1.0}',
                                },
                                {
                                    "role": "user",
                                    "content": f"Expected: {expected}\nOutput: {out[:2000]}",
                                },
                            ],
                            model=judge_model,
                            temperature=0.0,
                            max_tokens=100,
                        )
                        txt = resp.get("content", "")
                        score = float(json.loads(txt).get("score", 0)) if "{" in txt else 0.0
                    except (ValueError, json.JSONDecodeError, KeyError):
                        score = 1.0 if expected.lower() in out.lower() else 0.0

                results.append({
                    "input": inp,
                    "output": out[:4000],
                    "expected": expected,
                    "score": score,
                    "latency_ms": latency,
                })

            # calcular média
            valid_scores: list[float] = [float(r["score"]) for r in results if r["score"] is not None]
            avg_score = round(sum(valid_scores) / max(1, len(valid_scores)), 3) if valid_scores else 0.0
            eval_results = results

        # persistir EvalRun
        try:
            er = EvalRun(
                agent_id=agent_id,
                org_id=org_id,
                dataset_id=ds.id if ds else None,
                version_id=v.id,
                judge_model=judge_model,
                avg_score=avg_score,
                results=eval_results,
                extra_data={"auto": True}
            )
            db.add(er)
            await db.commit()
        except Exception:
            pass

        return JSONResponse({
            "ok": True,
            "version": v.version,
            "eval_triggered": eval_triggered,
            "eval_run_id": er.id if 'er' in locals() and er.id else None,
            "avg_score": avg_score,
            "case_count": len(eval_results)
        })


@router.get("/lab/artifacts/{art_id}/raw")
async def lab_artifact_raw(request: Request, art_id: str):
    org_id = await _org_filter(request)
    from aios.core.storage import read_artifact_text, get_artifact_content
    from aios.db.models import Artifact
    from fastapi.responses import JSONResponse
    async with db_session() as db:
        art = await db.get(Artifact, art_id)
        if not art or art.org_id != org_id:
            return JSONResponse({"error": "not found"}, status_code=404)
        text = await read_artifact_text(art_id, db, max_chars=20000)
        raw = await get_artifact_content(art_id, db, org_id=org_id)
        return JSONResponse({"id": art.id, "filename": art.filename, "content_type": art.content_type, "size_bytes": art.size_bytes, "text": text[:20000], "is_binary": raw is not None and len(raw) > 0 and text.startswith("Binary file")})


# ─── Automations (no-code workflows sem n8n) ───

@router.get("/automations", response_class=HTMLResponse)
async def automations_list(request: Request, filter: str = "all"):
    org_id = await _org_filter(request)
    from aios.db.models import Workflow, AutomationTrigger, WorkflowRun, Credential
    from aios.api.automations import AUTOMATION_TEMPLATES, automation_template_readiness
    async with db_session() as db:
        wfs = (await db.execute(select(Workflow).where(Workflow.org_id == org_id).order_by(Workflow.created_at.desc()))).scalars().all()
        trigs = (await db.execute(select(AutomationTrigger).where(AutomationTrigger.org_id == org_id))).scalars().all()
        triggers_map: dict[str, list] = {}
        for t in trigs:
            triggers_map.setdefault(t.workflow_id, []).append(t)
        # filter
        if filter != "all":
            if filter in ("webhook","cron","event"):
                wfs = [w for w in wfs if any(t.type==filter for t in triggers_map.get(w.id,[]))]
            elif filter == "failed":
                failed_ids = set((await db.execute(select(WorkflowRun.workflow_id).where(WorkflowRun.org_id==org_id, WorkflowRun.status=="failed"))).scalars().all())
                wfs = [w for w in wfs if w.id in failed_ids]
        # Last run per workflow in two queries instead of one query per workflow.
        runs_map: dict[str, list] = {}
        if wfs:
            wf_ids = [w.id for w in wfs]
            latest = dict((await db.execute(
                select(WorkflowRun.workflow_id, func.max(WorkflowRun.created_at))
                .where(WorkflowRun.workflow_id.in_(wf_ids))
                .group_by(WorkflowRun.workflow_id)
            )).all())
            if latest:
                for r in (await db.execute(
                    select(WorkflowRun)
                    .where(
                        WorkflowRun.workflow_id.in_(list(latest)),
                        WorkflowRun.created_at.in_(list(latest.values())),
                    )
                )).scalars().all():
                    runs_map.setdefault(r.workflow_id, r)
        recent_runs = (await db.execute(select(WorkflowRun).where(WorkflowRun.org_id==org_id).order_by(WorkflowRun.created_at.desc()).limit(20))).scalars().all()
        creds = (await db.execute(select(Credential).where(Credential.org_id==org_id))).scalars().all()
        runs_today = sum(1 for r in recent_runs if r.created_at and (datetime.now(timezone.utc).replace(tzinfo=None) - r.created_at).days == 0)
        failed_count = sum(1 for r in recent_runs if r.status=="failed")
        active_count = sum(1 for t in trigs if t.is_active)
    templates = {
        key: {**value, "readiness": automation_template_readiness(key, value)}
        for key, value in AUTOMATION_TEMPLATES.items()
    }
    return await _render("automations.html", request, title="Automações", workflows=wfs, triggers=trigs, triggers_map=triggers_map, runs_map=runs_map, recent_runs=recent_runs, credentials=creds, templates=templates, filter=filter, active_count=active_count, runs_today=runs_today, failed_count=failed_count)

@router.get("/automations/{wf_id}", response_class=HTMLResponse)
async def automation_detail(request: Request, wf_id: str):
    org_id = await _org_filter(request)
    from aios.db.models import Workflow, WorkflowNode, AutomationTrigger, WorkflowRun
    async with db_session() as db:
        wf = await db.get(Workflow, wf_id)
        if not wf or wf.org_id != org_id:
            return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)
        nodes = (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf_id).order_by(WorkflowNode.created_at))).scalars().all()
        triggers = (await db.execute(select(AutomationTrigger).where(AutomationTrigger.workflow_id==wf_id))).scalars().all()
        runs = (await db.execute(select(WorkflowRun).where(WorkflowRun.workflow_id==wf_id).order_by(WorkflowRun.created_at.desc()).limit(20))).scalars().all()
        agents = (await db.execute(select(Agent).where(Agent.org_id==org_id, Agent.status=="active").order_by(Agent.name))).scalars().all()
    return await _render("automation_detail.html", request, title=wf.name, wf=wf, nodes=nodes, triggers=triggers, runs=runs, agents=agents, last_result=request.query_params.get("result",""))

@router.get("/automations/{wf_id}/run/{run_id}", response_class=HTMLResponse)
async def automation_run_detail(request: Request, wf_id: str, run_id: str):
    org_id = await _org_filter(request)
    from aios.db.models import WorkflowRun
    async with db_session() as db:
        run = await db.get(WorkflowRun, run_id)
        if not run or run.workflow_id != wf_id or run.org_id != org_id:
            return HTMLResponse("<h2>Não encontrado</h2>", status_code=404)
    return await _render("automation_run.html", request, title="Execução", run=run)


@router.post("/automations/create")
async def automations_create(request: Request):
    org_id = await _org_filter(request)
    form = await request.form()
    name = form.get("name") or "Automação"
    desc = form.get("description") or ""
    ttype = form.get("trigger_type") or "webhook"
    tval = form.get("trigger_value") or ""
    from aios.db.models import Workflow, AutomationTrigger
    import uuid
    async with db_session() as db:
        wf = Workflow(org_id=org_id, name=name, description=desc, timeout_seconds=120, status="active" if ttype in ("webhook","cron","event") else "draft")
        db.add(wf)
        await db.flush()
        if ttype == "webhook":
            db.add(AutomationTrigger(workflow_id=wf.id, org_id=org_id, type="webhook", name="Webhook", config={}, webhook_path=f"wh_{uuid.uuid4().hex[:16]}", is_active=True))
        elif ttype == "cron":
            cron_expr = tval or "0 9 * * *"
            from croniter import croniter
            if not croniter.is_valid(cron_expr):
                return HTMLResponse(f"<h2>cron inválido: {cron_expr}</h2><a href='/dashboard/automations'>Voltar</a>", status_code=422)
            trig = AutomationTrigger(workflow_id=wf.id, org_id=org_id, type="cron", name="Agendamento", config={}, cron_expr=cron_expr, is_active=True)
            try:
                trig.next_run_at = croniter(cron_expr, datetime.now(timezone.utc)).get_next(datetime)
            except Exception:
                pass
            db.add(trig)
        elif ttype == "event":
            db.add(AutomationTrigger(workflow_id=wf.id, org_id=org_id, type="event", name="Evento", config={}, event_type=tval or "message.received", is_active=True))
        await db.commit()
        await db.refresh(wf)
    return RedirectResponse(f"/dashboard/automations/{wf.id}", status_code=303)

@router.post("/automations/from-template/{tid}")
async def automations_from_template(request: Request, tid: str):
    org_id = await _org_filter(request)
    from aios.api.automations import AUTOMATION_TEMPLATES, automation_template_readiness
    tpl = AUTOMATION_TEMPLATES.get(tid)
    if not tpl:
        return RedirectResponse("/dashboard/automations", status_code=303)
    readiness = automation_template_readiness(tid, tpl)
    if not readiness["runnable"]:
        from html import escape

        return HTMLResponse(
            "<h2>Template not ready</h2><pre>" + escape(json.dumps(readiness, ensure_ascii=False, indent=2)) + "</pre>",
            status_code=422,
        )
    from aios.db.models import Workflow, WorkflowNode, AutomationTrigger
    import uuid
    async with db_session() as db:
        wf = Workflow(org_id=org_id, name=tpl["name"], description=tpl["description"], timeout_seconds=120, status="active")
        db.add(wf)
        await db.flush()
        prev_id = None
        for nd in cast(list, tpl.get("nodes", [])):
            deps: list[str] = [prev_id] if nd.get("depends_on")==["__prev__"] and prev_id else []
            node = WorkflowNode(workflow_id=wf.id, label=nd.get("label",""), tool_name=nd.get("tool_name"), tool_args=nd.get("tool_args",{}), depends_on=deps, condition=nd.get("condition"), output_key=nd.get("output_key","result"))
            db.add(node)
            await db.flush()
            prev_id = node.id
        trig = cast(dict, tpl.get("trigger", {}))
        ttype = trig.get("type","webhook")
        if ttype == "webhook":
            db.add(AutomationTrigger(workflow_id=wf.id, org_id=org_id, type="webhook", name=trig.get("name",""), config={}, webhook_path=f"wh_{uuid.uuid4().hex[:16]}", is_active=True))
        elif ttype == "cron":
            cron_expr = trig.get("cron","0 9 * * *")
            from croniter import croniter
            if not croniter.is_valid(cron_expr):
                return HTMLResponse(f"<h2>cron inválido: {cron_expr}</h2><a href='/dashboard/automations/{wf.id}'>Voltar</a>", status_code=422)
            tr = AutomationTrigger(workflow_id=wf.id, org_id=org_id, type="cron", name=trig.get("name",""), config={}, cron_expr=cron_expr, is_active=True)
            try:
                tr.next_run_at = croniter(cron_expr, datetime.now(timezone.utc)).get_next(datetime)
            except Exception:
                pass
            db.add(tr)
        await db.commit()
        await db.refresh(wf)
    return RedirectResponse(f"/dashboard/automations/{wf.id}", status_code=303)

@router.post("/automations/{wf_id}/trigger")
async def automations_add_trigger(request: Request, wf_id: str):
    org_id = await _org_filter(request)
    form = await request.form()
    ttype = form.get("type") or "webhook"
    name = form.get("name") or ""
    val = form.get("value") or ""
    from aios.db.models import Workflow, AutomationTrigger
    import uuid
    async with db_session() as db:
        wf = await db.get(Workflow, wf_id)
        if not wf or wf.org_id != org_id:
            return RedirectResponse("/dashboard/automations", status_code=303)
        if wf.status == "archived":
            raise HTTPException(409, detail="workflow is archived")
        if ttype == "webhook":
            db.add(AutomationTrigger(workflow_id=wf_id, org_id=org_id, type="webhook", name=name, config={}, webhook_path=f"wh_{uuid.uuid4().hex[:16]}", is_active=True))
        elif ttype == "cron":
            cron_expr = val or "0 9 * * *"
            from croniter import croniter
            if not croniter.is_valid(cron_expr):
                return HTMLResponse(f"<h2>cron inválido: {cron_expr}</h2><a href='/dashboard/automations/{wf_id}'>Voltar</a>", status_code=422)
            tr = AutomationTrigger(workflow_id=wf_id, org_id=org_id, type="cron", name=name, config={}, cron_expr=cron_expr, is_active=True)
            try:
                tr.next_run_at = croniter(cron_expr, datetime.now(timezone.utc)).get_next(datetime)
            except Exception:
                pass
            db.add(tr)
        elif ttype == "event":
            if not val.strip():
                return HTMLResponse("<h2>event type required</h2>", status_code=422)
            db.add(AutomationTrigger(workflow_id=wf_id, org_id=org_id, type="event", name=name, config={}, event_type=val.strip(), is_active=True))
        else:
            return HTMLResponse("<h2>unknown trigger type</h2>", status_code=422)
        wf.status = "active"
        await db.commit()
    return RedirectResponse(f"/dashboard/automations/{wf_id}", status_code=303)

@router.get("/automations/{wf_id}/trigger/{tid}/toggle")
async def automations_toggle_trigger(request: Request, wf_id: str, tid: str):
    org_id = await _org_filter(request)
    from aios.db.models import AutomationTrigger
    async with db_session() as db:
        tr = await db.get(AutomationTrigger, tid)
        if tr and tr.org_id == org_id:
            tr.is_active = not tr.is_active
            await db.commit()
    return RedirectResponse(f"/dashboard/automations/{wf_id}", status_code=303)

@router.get("/automations/{wf_id}/trigger/{tid}/delete")
async def automations_delete_trigger(request: Request, wf_id: str, tid: str):
    org_id = await _org_filter(request)
    from aios.db.models import AutomationTrigger
    async with db_session() as db:
        tr = await db.get(AutomationTrigger, tid)
        if tr and tr.org_id == org_id:
            await db.delete(tr)
            await db.commit()
    return RedirectResponse(f"/dashboard/automations/{wf_id}", status_code=303)

@router.post("/automations/{wf_id}/node")
async def automations_add_node(request: Request, wf_id: str):
    org_id = await _org_filter(request)
    form = await request.form()
    label = fstr(form, "label")
    tool_val = fstr(form, "tool_name")
    deps_raw = fstr(form, "depends_on")
    from aios.db.models import Workflow, WorkflowNode
    async with db_session() as db:
        wf = await db.get(Workflow, wf_id)
        if not wf or wf.org_id != org_id:
            return RedirectResponse("/dashboard/automations", status_code=303)
        if wf.status == "archived":
            raise HTTPException(409, detail="workflow is archived")
        agent_id = None
        tool_name = None
        if tool_val.startswith("agent:"):
            agent_id = tool_val.split(":",1)[1]
        elif tool_val:
            tool_name = tool_val
        if agent_id:
            ag = await db.get(Agent, agent_id)
            if not ag or ag.org_id != org_id:
                raise HTTPException(400, detail="agent not found in org")
            if ag.status != "active":
                raise HTTPException(409, detail=f"agent {ag.name} is not active")
        # resolve depends_on by label or id
        depends = []
        if deps_raw.strip():
            all_nodes = (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf_id))).scalars().all()
            label_map = {n.label: n.id for n in all_nodes if n.label}
            for part in deps_raw.split(","):
                part=part.strip()
                if not part:
                    continue
                depends.append(label_map.get(part, part))
        default_args: dict = {}
        if tool_name == "http_request":
            default_args = {"url": "https://httpbin.org/post", "method": "POST", "body": {"msg": "hello {{json.input}}"}, "headers": {}}
        elif tool_name == "wait":
            default_args = {"seconds": 2}
        elif tool_name == "transform":
            default_args = {"input": {"raw": "{{json}}"}, "mapping": {"msg": "valor {{input.raw}}"} }
        elif tool_name == "code":
            default_args = {"code": "output = {'echo': input_data}", "input_data": {}}
        elif tool_name == "if_branch":
            default_args = {"condition": "input.get('valor',0) > 10", "input": {"valor": 5}}
        node = WorkflowNode(workflow_id=wf_id, label=label, agent_id=agent_id, tool_name=tool_name, tool_args=default_args, depends_on=depends, output_key="result")
        db.add(node)
        await db.commit()
    return RedirectResponse(f"/dashboard/automations/{wf_id}", status_code=303)

@router.post("/automations/{wf_id}/node/{nid}/delete")
async def automations_delete_node(request: Request, wf_id: str, nid: str):
    org_id = await _org_filter(request)
    from aios.db.models import Workflow, WorkflowNode
    async with db_session() as db:
        wf = await db.get(Workflow, wf_id)
        nd = await db.get(WorkflowNode, nid)
        if wf and nd and wf.org_id == org_id and nd.workflow_id == wf_id:
            await db.delete(nd)
            await db.commit()
    return RedirectResponse(f"/dashboard/automations/{wf_id}", status_code=303)

@router.get("/automations/{wf_id}/delete")
async def automations_delete(request: Request, wf_id: str):
    org_id = await _org_filter(request)
    from aios.db.models import Workflow, WorkflowNode, AutomationTrigger, WorkflowRun
    from sqlalchemy import select
    async with db_session() as db:
        wf = await db.get(Workflow, wf_id)
        if wf and wf.org_id == org_id:
            # delete related triggers, nodes, runs
            trigs = (await db.execute(select(AutomationTrigger).where(AutomationTrigger.workflow_id==wf_id))).scalars().all()
            for t in trigs:
                await db.delete(t)
            nodes = (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf_id))).scalars().all()
            for n in nodes:
                await db.delete(n)
            runs = (await db.execute(select(WorkflowRun).where(WorkflowRun.workflow_id==wf_id))).scalars().all()
            for r in runs:
                await db.delete(r)
            await db.delete(wf)
            await db.commit()
    return RedirectResponse("/dashboard/automations", status_code=303)

@router.post("/automations/{wf_id}/duplicate")
async def automations_duplicate(request: Request, wf_id: str):
    org_id = await _org_filter(request)
    from aios.db.models import Workflow, WorkflowNode, AutomationTrigger
    from sqlalchemy import select
    import uuid
    async with db_session() as db:
        wf = await db.get(Workflow, wf_id)
        if not wf or wf.org_id != org_id:
            return RedirectResponse("/dashboard/automations", status_code=303)
        new_wf = Workflow(org_id=org_id, name=f"{wf.name} (cópia)", description=wf.description, timeout_seconds=wf.timeout_seconds, status="active")
        db.add(new_wf)
        await db.flush()
        # copy nodes
        nodes = (await db.execute(select(WorkflowNode).where(WorkflowNode.workflow_id==wf_id))).scalars().all()
        id_map = {}
        for n in nodes:
            new_id = str(uuid.uuid4())
            id_map[n.id] = new_id
            new_node = WorkflowNode(id=new_id, workflow_id=new_wf.id, label=n.label, agent_id=n.agent_id, tool_name=n.tool_name, tool_args=n.tool_args, depends_on=[id_map.get(d, d) for d in (n.depends_on or [])], condition=n.condition, output_key=n.output_key, timeout_seconds=n.timeout_seconds, position=n.position, on_failure=n.on_failure, retry_count=n.retry_count)
            db.add(new_node)
        # copy triggers
        trigs = (await db.execute(select(AutomationTrigger).where(AutomationTrigger.workflow_id==wf_id))).scalars().all()
        for t in trigs:
            new_trig = AutomationTrigger(workflow_id=new_wf.id, org_id=org_id, type=t.type, name=t.name, config=t.config, webhook_path=f"wh_{uuid.uuid4().hex[:16]}" if t.type=="webhook" else None, cron_expr=t.cron_expr, event_type=t.event_type, is_active=False)
            db.add(new_trig)
        await db.commit()
    return RedirectResponse(f"/dashboard/automations/{new_wf.id}", status_code=303)

@router.post("/automations/{wf_id}/run")
async def automations_run(request: Request, wf_id: str):
    org_id = await _org_filter(request)
    form = await request.form()
    inp = fstr(form, "input") or fstr(form, "message") or "{}"
    from aios.db.models import Workflow, WorkflowRun
    from sqlalchemy.orm import selectinload
    async with db_session() as db:
        wf = await db.get(Workflow, wf_id, options=[selectinload(Workflow.nodes)])
        if not wf or wf.org_id != org_id:
            return RedirectResponse("/dashboard/automations", status_code=303)
        if wf.status == "archived":
            raise HTTPException(409, detail="workflow is archived")
        run = WorkflowRun(workflow_id=wf_id, org_id=org_id, status="pending", inputs={"input": inp})
        db.add(run)
        await db.commit()
        await db.refresh(run)
        try:
            from aios.tasks.queue import enqueue_job
            await enqueue_job("aios.tasks.jobs.workflow_run_job", {"workflow_id": wf_id, "run_id": run.id})
        except Exception:
            from aios.core.workflow import WorkflowDef, WorkflowNode as WNode, WorkflowEngine
            wdef = WorkflowDef(id=wf.id, name=wf.name, timeout=wf.timeout_seconds)
            for n in wf.nodes:
                wdef.nodes[n.id] = WNode(id=n.id, agent_id=n.agent_id, tool_name=n.tool_name, tool_args=n.tool_args or {}, depends_on=n.depends_on or [], condition=n.condition, output_key=n.output_key, timeout=n.timeout_seconds, on_failure=n.on_failure or "fail", retry_count=n.retry_count or 0)
            eng = WorkflowEngine()
            res = await eng.run(wdef, run.id, inp)
            run.status = "done" if res.ok() else "failed"
            run.outputs = res.outputs
            run.node_status = res.node_status
            if res.errors:
                run.error = str(res.errors)[:2000]
            await db.commit()
    return RedirectResponse(f"/dashboard/automations/{wf_id}?result=ok", status_code=303)


@router.get("/workflow-templates", response_class=HTMLResponse)
async def workflow_templates_page(request: Request):
    org_id = await _org_filter(request)
    from aios.core.workflow_templates import list_evaluated_templates
    from aios.db.models import Organization

    org_plan = None
    async with db_session() as db:
        org = await db.get(Organization, org_id)
        if org:
            org_plan = (org.extra_data or {}).get("plan") if isinstance(org.extra_data, dict) else None
            # fallback to default if missing
            if not org_plan:
                org_plan = "free"
    templates = list_evaluated_templates(org_plan)
    return await _render(
        "dashboard/workflow_templates.html",
        request,
        title="Modelos de workflow",
        templates=templates,
        org_plan=org_plan or "free",
    )

@router.post("/automations/credentials")
async def automations_cred_create(request: Request, name: str = Form(...), cred_type: str = Form("bearer"), value: str = Form(...)):
    """Modal form on the automations page (API twin: POST /api/automations/credentials)."""
    org_id = await _org_filter(request)
    from aios.core.secrets import encrypt_secret
    from aios.db.models import Credential

    async with db_session() as db:
        db.add(Credential(
            org_id=org_id, name=name.strip()[:255], cred_type=cred_type or "bearer",
            data_enc=encrypt_secret(json.dumps({"value": value})),
        ))
        await db.commit()
    return RedirectResponse("/dashboard/automations", status_code=303)


@router.get("/automations/credentials/{cid}/delete")
async def automations_cred_delete(request: Request, cid: str):
    org_id = await _org_filter(request)
    from aios.db.models import Credential
    async with db_session() as db:
        c = await db.get(Credential, cid)
        if c and c.org_id == org_id:
            await db.delete(c)
            await db.commit()
    return RedirectResponse("/dashboard/automations", status_code=303)

# ─── Routines (read-only normalized view) ───

@router.get("/routines", response_class=HTMLResponse)
async def routines_list(request: Request, source_type: str = "", mode: str = "", agent_id: str = "", q: str = "", enabled: str = ""):
    org_id = await _org_filter(request)
    from aios.core.routines import list_routines

    async with db_session() as db:
        rows = await list_routines(
            db,
            org_id,
            agent_id=agent_id or None,
            source_type=source_type or None,
            mode=mode or None,
            include_disabled=True,
        )
    if enabled == "enabled":
        rows = [r for r in rows if r.enabled]
    elif enabled == "disabled":
        rows = [r for r in rows if not r.enabled]
    if q:
        ql = q.lower()
        rows = [
            r
            for r in rows
            if ql in r.name.lower() or ql in r.routine_id.lower() or ql in (r.job_name or "").lower()
        ]
    return await _render(
        "routines.html",
        request,
        title="Rotinas",
        routines=rows,
        source_type=source_type,
        mode=mode,
        agent_id=agent_id,
        q=q,
        enabled=enabled,
        total=len(rows),
    )


@router.get("/routines/{routine_id:path}", response_class=HTMLResponse)
async def routine_detail(request: Request, routine_id: str):
    org_id = await _org_filter(request)
    from aios.core.routines import get_routine

    async with db_session() as db:
        r = await get_routine(db, org_id, routine_id)
    if not r:
        return HTMLResponse("<h2>Rotina não encontrada</h2><a href='/dashboard/routines'>Voltar</a>", status_code=404)
    return await _render("routine_detail.html", request, title=r.name, r=r)


@router.post("/routines/{routine_id:path}/toggle")
async def routine_toggle(request: Request, routine_id: str, enabled: str = Form("")):
    """Toggle an org-owned AutomationTrigger. Other routine sources stay read-only."""
    org_id = await _org_filter(request)
    prefix = "automation_cron:"
    if not routine_id.startswith(prefix):
        raise HTTPException(status_code=400, detail="Rotina não pode ser alternada")
    from aios.db.models import AutomationTrigger

    trigger_id = routine_id[len(prefix):]
    async with db_session() as db:
        trig = await db.get(AutomationTrigger, trigger_id)
        if not trig or trig.org_id != org_id:
            raise HTTPException(status_code=404, detail="Rotina não encontrada")
        trig.is_active = str(enabled).lower() in ("1", "true", "on", "yes")
        await db.commit()
    return RedirectResponse(f"/dashboard/routines/{routine_id}", status_code=303)


# ─── Missions (loop control: read-only view + human cancel) ───

@router.get("/missions", response_class=HTMLResponse)
async def missions_list(request: Request):
    org_id = await _org_filter(request)
    from aios.governance.mission import Mission

    async with db_session() as db:
        rows = (
            await db.execute(
                select(Mission)
                .where(Mission.org_id == org_id)
                .order_by(Mission.created_at.desc())
                .limit(200)
            )
        ).scalars().all()
    missions = [
        {
            "id": m.id,
            "title": m.title or m.objective[:80],
            "state": m.state,
            "risk_class": m.risk_class,
            "budget": m.budget,
            "spent": float((m.extra_data or {}).get("spent") or 0),
            "deadline": m.deadline,
            "created_at": m.created_at,
        }
        for m in rows
    ]
    counts: dict[str, int] = {}
    for m in missions:
        counts[m["state"]] = counts.get(m["state"], 0) + 1
    return await _render(
        "missions.html", request, title="Missões", missions=missions, counts=counts
    )


@router.get("/missions/{mission_id}", response_class=HTMLResponse)
async def mission_detail(request: Request, mission_id: str):
    org_id = await _org_filter(request)
    from aios.governance.mission import (
        Mission,
        MissionEvent,
        load_mission_tasks,
        mission_status_to_dict,
    )

    async with db_session() as db:
        mission = await db.get(Mission, mission_id)
        if mission is None or mission.org_id != org_id:
            return HTMLResponse(
                "<h2>Missão não encontrada</h2><a href='/dashboard/missions'>Voltar</a>",
                status_code=404,
            )
        tasks = await load_mission_tasks(db, mission.id)
        events = (
            await db.execute(
                select(MissionEvent)
                .where(MissionEvent.mission_id == mission.id)
                .order_by(MissionEvent.created_at.desc())
                .limit(20)
            )
        ).scalars().all()
        status = mission_status_to_dict(mission, tasks, events)
        status["spent"] = float((mission.extra_data or {}).get("spent") or 0)
    return await _render(
        "mission_detail.html", request, title=mission.title or "Missão", m=status
    )


@router.post("/missions/{mission_id}/cancel")
async def mission_cancel(request: Request, mission_id: str):
    """Human stop switch for a running loop. Cancellation is not a loop decision."""
    org_id = await _org_filter(request)
    from aios.governance.mission import (
        Mission,
        MissionTransitionError,
        cancel_mission,
    )

    async with db_session() as db:
        mission = await db.get(Mission, mission_id)
        if mission is None or mission.org_id != org_id:
            raise HTTPException(status_code=404, detail="Missão não encontrada")
        try:
            await cancel_mission(
                db,
                mission,
                actor_id=getattr(request.state, "user_id", "") or "",
                reason="cancelled in dashboard",
            )
        except MissionTransitionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await db.commit()
    return RedirectResponse(f"/dashboard/missions/{mission_id}", status_code=303)


@router.get("/wizard", response_class=HTMLResponse)
async def wizard_page(request: Request):
    return await _render("wizard.html", request, title="Assistente 60s")

@router.get("/dev", response_class=HTMLResponse)
async def dev_page(request: Request):
    return await _render(
        "dev.html",
        request,
        title="Dev Claude+Codex",
        dev_subprocess_enabled=bool(settings.dev_subprocess_enabled),
    )

@router.get("/proposal", response_class=HTMLResponse)
async def proposal_page(request: Request):
    if not settings.billing_enabled:
        raise HTTPException(404, "Not found")
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import Organization
        from aios.core.limits import get_monthly_usage
        org = await db.get(Organization, org_id)
        monthly = await get_monthly_usage(org_id, db)
        from aios.db.models import Agent as _Ag2
        agent_count = (await db.execute(select(func.count(_Ag2.id)).where(_Ag2.org_id == org_id))).scalar() or 0
        # Honest projection from the numbers shown on the page: messages are
        # measured, 3min @ R$25/h and USD->BRL 5.5 are stated estimates, and ROI
        # is their ratio -- never a hardcoded constant, never floored: zero
        # messages project zero savings.
        msgs = monthly["total_messages"]
        economia = int(msgs * 1.25)
        cost_brl = (monthly["total_cost"] or 0) * 5.5
        roi = round(economia / cost_brl, 1) if cost_brl > 0 else 0.0
        return await _render("proposal.html", request, title="Proposta", org=org, date=__import__("datetime").date.today().isoformat(), economia=economia, msgs=msgs, cost=monthly["total_cost"], roi=str(roi), plan=monthly["plan"], agents=agent_count, channels="whatsapp")

@router.post("/billing/trial")
async def billing_trial(request: Request):
    if not settings.billing_enabled:
        raise HTTPException(404, "Not found")
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import Organization
        org = await db.get(Organization, org_id)
        if org:
            data = dict(org.extra_data or {})
            if data.get("trial_used"):
                return RedirectResponse("/dashboard/billing?error=trial_used", status_code=303)
            import datetime as _dt
            data["plan"] = "pro"
            data["trial"] = True
            data["trial_until"] = (_dt.date.today() + _dt.timedelta(days=14)).isoformat()
            data["trial_used"] = True
            org.extra_data = data
            await db.commit()
    return RedirectResponse("/dashboard/billing?trial=ok", status_code=303)

@router.post("/wizard/create", response_class=HTMLResponse)
async def wizard_create(request: Request, phone: str = Form(...), vertical: str = Form("support")):
    org_id = await _org_filter(request)
    from aios.templates import apply_template
    from aios.db.models import Agent, ChannelConnection
    from aios.core.secrets import encrypt_channel_config
    from aios.config import settings
    import re as _re, uuid as _uuid
    if not _re.match(r"^\d{10,15}$", phone):
        return await _render("wizard.html", request, title="Assistente 60s", error="WhatsApp inválido: use 5511999999999 (10-15 dígitos)")
    # cria agente do vertical
    tpl_map = {"clinica": "support", "imobiliaria": "sdr", "ecommerce": "support"}
    atype = tpl_map.get(vertical, vertical)
    tpl = apply_template(atype) if atype in TEMPLATES else apply_template("support")
    extra_data: dict = {}
    if atype in ("car_dealership_us_lead_capture", "car_dealership_us_lead_follow_up"):
        extra_data = {
            "workflow_class": atype,
            "workflow_registry": "aios.verticals.car_dealership_us.workflows",
            "icm": {"workspace_id": "cd_us_ops", "stage_id": atype},
            "car_dealership_us_profile": {
                "business_name": "Example Motors (US)",
                "services": [
                    {"name": "New vehicle sales", "notes": "Quote from approved inventory/pricing system"},
                    {"name": "Used vehicle sales"},
                    {"name": "Trade-in appraisal", "notes": "Schedule in-person appraisal"},
                ],
                "hours": {
                    "mon": "09:00-19:00", "tue": "09:00-19:00", "wed": "09:00-19:00",
                    "thu": "09:00-19:00", "fri": "09:00-19:00", "sat": "10:00-18:00", "sun": "closed",
                },
                "escalation_rules": {
                    "lawyer": "general_manager", "attorney": "general_manager",
                    "lemon law": "general_manager", "warranty dispute": "service_manager",
                    "financing complaint": "finance_manager",
                },
                "max_follow_ups": 2,
                "min_hours_between_follow_ups": 24,
            },
        }
    async with db_session() as db:
        if await _agent_name_taken(db, org_id, f"Bot {vertical.capitalize()}"):
            return await _render("wizard.html", request, title="Assistente 60s", error="Já existe um agente com este nome nesta organização. Exclua o agente existente antes de criar outro.")
        ag = Agent(
            org_id=org_id,
            name=f"Bot {vertical.capitalize()}",
            agent_type=atype,
            system_prompt=tpl.get("system_prompt", ""),
            llm_config=tpl.get("llm_config", {}),
            tools=tpl.get("tools", []),
            memory_config=tpl.get("memory_config", {}),
            extra_data=extra_data or None,
        )
        db.add(ag)
        await db.flush()
        # cria instância evolution com uuid para evitar colisão
        from aios.core.evolution_api import evo_create_instance
        inst_name = f"wizard{_uuid.uuid4().hex[:6]}"
        try:
            await evo_create_instance(inst_name)
        except Exception:
            pass
        ch = ChannelConnection(org_id=org_id, label=f"WhatsApp {phone}", channel_type="evolution", config=encrypt_channel_config({"server_url": settings.evolution_server_url, "api_key": settings.evolution_api_key, "instance": inst_name}), agent_id=ag.id, is_active=True)
        db.add(ch)
        await db.commit()
    return RedirectResponse("/dashboard/evolution", status_code=303)

@router.get("/lojista", response_class=HTMLResponse)
async def lojista_page(request: Request):
    from aios.templates.solutions import SOLUTIONS
    return await _render("lojista.html", request, title="Começar em 1 minuto", solutions=SOLUTIONS)

@router.post("/lojista/create", response_class=HTMLResponse)
async def lojista_create(request: Request, phone: str = Form(...), solution: str = Form(...), business: str = Form(...)):
    org_id = await _org_filter(request)
    from aios.templates import apply_template
    from aios.templates.solutions import get_solution
    from aios.db.models import Agent, ChannelConnection
    from aios.core.secrets import encrypt_channel_config
    from aios.config import settings
    import re as _re, uuid as _uuid
    try:
        sol = get_solution(solution)
    except ValueError:
        from aios.templates.solutions import SOLUTIONS
        return await _render("lojista.html", request, title="Começar em 1 minuto", solutions=SOLUTIONS, error="Escolha: vender, atender ou recuperar")
    if not _re.match(r"^\d{10,15}$", phone):
        from aios.templates.solutions import SOLUTIONS
        return await _render("lojista.html", request, title="Começar em 1 minuto", solutions=SOLUTIONS, error="WhatsApp inválido: use 5511999999999")
    business = business.strip()[:500] or "negócio local"
    tpl = apply_template(sol["agent_type"])
    prompt = f"Negócio: {business}.\n\n{sol['addon']}\n\n{tpl.get('system_prompt','')}"
    # The pack is an overlay on the template, not a replacement: taking it
    # verbatim stripped the agent of web_search/send_email/http_request that
    # its own agent_type ships with.
    tools = list(dict.fromkeys([*tpl.get("tools", []), *sol["tools"]]))
    async with db_session() as db:
        agent_name = f"{sol['agent_name']} — {business[:30]}"
        if await _agent_name_taken(db, org_id, agent_name):
            from aios.templates.solutions import SOLUTIONS
            return await _render("lojista.html", request, title="Começar em 1 minuto", solutions=SOLUTIONS, error="Já existe um agente com este nome nesta organização. Exclua o agente existente antes de criar outro.")
        ag = Agent(org_id=org_id, name=agent_name, agent_type=sol["agent_type"], system_prompt=prompt, llm_config=tpl.get("llm_config",{}), tools=tools, memory_config=tpl.get("memory_config",{}))
        db.add(ag)
        await db.flush()
        from aios.core.evolution_api import evo_create_instance
        inst_name = f"lojista{_uuid.uuid4().hex[:6]}"
        try:
            await evo_create_instance(inst_name)
        except Exception:
            pass
        ch = ChannelConnection(org_id=org_id, label=f"WhatsApp {phone}", channel_type="evolution", config=encrypt_channel_config({"server_url": settings.evolution_server_url, "api_key": settings.evolution_api_key, "instance": inst_name}), agent_id=ag.id, is_active=True)
        db.add(ch)
        await db.commit()
    return RedirectResponse("/dashboard/evolution", status_code=303)

# ─── Funis de Vendas (Vendas opera, Dados analisa) ───
#
# A funnel is a named pipeline both teams work on the same object: Sales owns the
# stage ladder and moves deals, the Data team reads and posts findings it cannot
# later have edited by Sales. The split is enforced here, not in the template, so
# it holds for browser and API alike.

_DEFAULT_STAGES = ["prospection", "qualification", "proposal", "negotiation", "closed_won"]
# Every stage the kanban board can render or receive a drop into.
_CRM_BOARD_STAGES = ["prospection", "mql", "sql", "opportunity", "closed_won", "closed_lost"]
_SALES_STAGES_KEY = "stages"


def _stage_list(funnel) -> list[str]:
    stages = (funnel.extra_data or {}).get(_SALES_STAGES_KEY) or []
    return [s for s in stages if isinstance(s, str) and s.strip()] or list(_DEFAULT_STAGES)


def _funnel_stats(deals: list) -> dict:
    total = len(deals)
    won = [d for d in deals if d.stage == "closed_won"]
    return {
        "total": total,
        "value": sum(float(d.value or 0) for d in deals),
        "won": len(won),
        "won_value": sum(float(d.value or 0) for d in won),
        "win_rate": (len(won) / total * 100) if total else 0.0,
    }


def _agg_funnel_stats(rows) -> dict:
    total = sum(int(r.count) for r in rows)
    won = sum(int(r.won_count) for r in rows)
    return {
        "total": total,
        "value": sum(float(r.value or 0) for r in rows),
        "won": won,
        "won_value": sum(float(r.won_value or 0) for r in rows),
        "win_rate": (won / total * 100) if total else 0.0,
    }


# Below this many deals ever occupying a stage, a percentage is noise that Sales
# would read as a trend. Such stages report "n insufficient" instead of a number,
# because "1 of 1 advanced = 100%" is a false positive waiting to mislead.
_MIN_STAGE_N = 5


async def _stage_transitions(db, org_id: str, stages: list[str], deal_ids: set[str]) -> dict:
    """stage slug -> set of deal_ids recorded as having moved out of it.

    Reads CrmDealVersion (field="stage") -- the audit trail written on every stage
    change. Missing history is a normal state, not an error: it simply yields no
    rate rather than a fabricated one.
    """
    from sqlalchemy import select
    from aios.db.models import CrmDealVersion
    if not deal_ids or not stages:
        return {}
    known = set(stages)
    out: dict[str, set] = {}
    rows = (await db.execute(
        select(CrmDealVersion.deal_id, CrmDealVersion.old_value)
        .where(CrmDealVersion.org_id == org_id, CrmDealVersion.field == "stage")
    )).all()
    for deal_id, old in rows:
        if deal_id in deal_ids and old in known:
            out.setdefault(old, set()).add(deal_id)
    return out


def _columns(stages: list[str], deals: list, transitions: dict | None = None) -> list[dict]:
    """One column per stage, in order.

    `transitions` maps a stage slug to the set of deal_ids that have MOVED OUT of
    it, derived from CrmDealVersion rows where field="stage".

    Why the event log and not `deal.stage`: a deal that advanced is no longer in
    the old column, so a snapshot cannot see it. Computing "how many left this
    stage" from current rows is structurally always zero, which renders every
    stage as 100% stalled. The version table is the only source that can answer it.
    """
    transitions = transitions or {}
    by_stage: dict[str, list] = {}
    known = set(stages)
    for d in deals:
        by_stage.setdefault(d.stage or stages[0], []).append(d)
    advancing = [s for s in stages if s not in ("closed_won", "closed_lost")]
    cols = []
    for i, s in enumerate(stages):
        here = by_stage.get(s, [])
        rate = None
        n_rate = None
        if s in advancing and i + 1 < len(stages):
            moved_ids = transitions.get(s)
            # Absent history means "unknown who advanced", NOT "nobody advanced".
            # Reporting 0% would tell Sales every deal is stalled when the truth
            # is the audit trail predates the funnel. Stay silent instead.
            if moved_ids is not None:
                # Denominator is everyone who ever occupied the stage: current
                # residents plus those recorded as having moved on. Using only
                # residents would measure the survivors, not the stage.
                entered = len(here) + len(moved_ids)
                if entered >= _MIN_STAGE_N:
                    rate = (len(moved_ids) / entered * 100)
                    n_rate = entered
        cols.append({
            "stage": s,
            "deals": here,
            "value": sum(float(d.value or 0) for d in here),
            "rate": rate,
            "n_rate": n_rate,
        })
    # A stage the ladder no longer has (Sales renamed a rung) gets its own column
    # at the end. Dropping those deals would silently change every rate above;
    # guessing which rung they belong to would be inventing data.
    for s, ds in by_stage.items():
        if s not in known:
            cols.append({
                "stage": f"{s} (fora do funil)",
                "deals": ds,
                "value": sum(float(d.value or 0) for d in ds),
                "rate": None,
                "n_rate": None,
            })
    return cols


@router.get("/funnels", response_class=HTMLResponse)
async def funnels_page(request: Request):
    org_id = await _org_filter(request)
    from aios.db.models import SalesFunnel, FunnelInsight, CrmDeal
    async with db_session() as db:
        funnels = (await db.execute(
            select(SalesFunnel).where(SalesFunnel.org_id == org_id)
            .order_by(SalesFunnel.created_at.desc())
        )).scalars().all()
        pipeline_key = func.coalesce(func.nullif(CrmDeal.pipeline, ""), "default")
        agg_rows = (await db.execute(
            select(
                pipeline_key.label("pipeline"),
                func.count(CrmDeal.id).label("count"),
                func.sum(func.coalesce(CrmDeal.value, 0)).label("value"),
                func.sum(case((CrmDeal.stage == "closed_won", 1), else_=0)).label("won_count"),
                func.sum(case((CrmDeal.stage == "closed_won", func.coalesce(CrmDeal.value, 0)), else_=0)).label("won_value"),
            ).where(CrmDeal.org_id == org_id).group_by(pipeline_key)
        )).all()
        by_pipeline = {r.pipeline: r for r in agg_rows}
        open_insights = (await db.execute(
            select(FunnelInsight).where(FunnelInsight.org_id == org_id, FunnelInsight.resolved.is_(False))
        )).scalars().all()
        open_by_funnel: dict[str, int] = {}
        for i in open_insights:
            open_by_funnel[i.funnel_id] = open_by_funnel.get(i.funnel_id, 0) + 1
        rows = []
        for f in funnels:
            row = by_pipeline.get(f.pipeline)
            st = _agg_funnel_stats([row] if row is not None else [])
            rows.append({
                "id": f.id, "name": f.name, "description": f.description,
                "pipeline": f.pipeline, "is_active": f.is_active,
                "stage_list": _stage_list(f),
                "deal_count": st["total"], "deal_value": st["value"],
                "open_insight_count": open_by_funnel.get(f.id, 0),
            })
        agg = _agg_funnel_stats(agg_rows)
        return await _render(
            "funnels.html", request, title="Funis de Vendas", funnels=rows,
            total_deals=agg["total"], total_value=agg["value"],
            open_insights=len(open_insights), win_rate=agg["win_rate"],
        )


@router.post("/funnels/create")
async def funnel_create(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    stages: str = Form(...),
    pipeline: str = Form("default"),
):
    org_id = await _org_filter(request)
    name = name.strip()[:255]
    if not name:
        return RedirectResponse("/dashboard/funnels?error=name", status_code=303)
    pipeline = (pipeline.strip() or "default")[:50]
    ladder = [s.strip()[:30] for s in stages.splitlines() if s.strip()][:20]
    if not ladder:
        ladder = list(_DEFAULT_STAGES)
    from aios.db.models import SalesFunnel
    async with db_session() as db:
        db.add(SalesFunnel(
            org_id=org_id, name=name, description=description.strip()[:2000],
            pipeline=pipeline, extra_data={_SALES_STAGES_KEY: ladder},
        ))
        await db.commit()
    return RedirectResponse("/dashboard/funnels", status_code=303)


_ADVISOR_QUESTIONS = [
    ("offer", "O que vocês vendem, para quem, e qual problema isso resolve?"),
    ("sources", "De onde chegam os contatos hoje? Quais fontes costumam trazer bons clientes?"),
    ("qualification", "Como vocês decidem se um contato vale acompanhamento? Que sinais precisam confirmar?"),
    ("stages", "Quais passos um negócio percorre, da primeira conversa até ganho ou perda? Um passo por linha ajuda."),
    ("followup", "Quem cuida de cada negócio e como vocês fazem o próximo contato? Quanto costuma durar uma venda?"),
    ("goals", "Que resultado vocês acompanham e onde os negócios mais costumam travar? Separe metas desejadas de resultados reais."),
]


def _advisor_proposal(answers, evidence):
    stages = [x.strip()[:30] for x in answers.get("stages", "").splitlines() if x.strip()]
    if len(stages) < 2:
        return {}
    if not any(x.lower() in ("closed_won", "ganho", "ganha", "fechado ganho") for x in stages):
        stages.append("ganho")
    if not any(x.lower() in ("closed_lost", "perdido", "perdida") for x in stages):
        stages.append("perdido")
    return {
        "name": "Pipeline comercial",
        "description": "Etapas sugeridas a partir do processo informado pela equipe.",
        "stages": stages,
        "guidance": {s: "Registre o próximo passo e quem ficou responsável." for s in stages},
        "measures": [
            {"key": "open_deals", "name": "Negócios em andamento", "meaning": "Quantos negócios estão registrados no CRM.", "why": "Ajuda a ver o volume de trabalho aberto.", "calculation": "Contagem dos negócios atuais no CRM.", "action": "Revise negócios sem próximo passo.", "supported": True},
            {"key": "win_rate", "name": "Percentual ganho", "meaning": "Parte dos negócios registrados que está marcada como ganha.", "why": "Mostra o resultado observado no cadastro atual.", "calculation": f"{evidence.get('won', 0)} ganhos entre {evidence.get('total', 0)} negócios; pode refletir histórico incompleto.", "action": "Confira se ganhos e perdas são registrados com consistência.", "supported": evidence.get("total", 0) > 0},
        ],
        "evidence": evidence,
        "assumptions": ["O CRM representa apenas os negócios que a equipe registrou."],
        "open_questions": ["Ainda não há histórico suficiente para metas de conversão confiáveis."],
    }


@router.get("/funnels/advisor", response_class=HTMLResponse)
async def funnel_advisor(request: Request):
    from aios.db.models import SalesPipelineAssessment, CrmDeal
    org_id = await _org_filter(request)
    async with db_session() as db:
        assessment = (await db.execute(select(SalesPipelineAssessment).where(
            SalesPipelineAssessment.org_id == org_id,
            SalesPipelineAssessment.status.notin_(["implemented", "rejected"]),
        ).order_by(SalesPipelineAssessment.updated_at.desc()))).scalars().first()
        if not assessment:
            assessment = SalesPipelineAssessment(org_id=org_id)
            db.add(assessment)
            await db.flush()
        deals = (await db.execute(select(CrmDeal).where(CrmDeal.org_id == org_id))).scalars().all()
        assessment.crm_evidence = {"total": len(deals), "won": sum(1 for d in deals if d.stage == "closed_won"),
                                   "open": sum(1 for d in deals if d.stage not in ("closed_won", "closed_lost")),
                                   "stages": sorted({d.stage for d in deals})}
        await db.commit()
        answers = assessment.answers or {}
        return await _render("funnel_advisor.html", request, title="Orientador comercial",
                             assessment=assessment, answers=answers, questions=_ADVISOR_QUESTIONS,
                             next_key=next((k for k, _ in _ADVISOR_QUESTIONS if not answers.get(k, "").strip()), None),
                             question_map=dict(_ADVISOR_QUESTIONS))


@router.post("/funnels/advisor/{assessment_id}/answer")
async def funnel_advisor_answer(request: Request, assessment_id: str,
                                answer: str = Form(...), field: str = Form(...)):
    from aios.db.models import SalesPipelineAssessment
    org_id = await _org_filter(request)
    if field not in dict(_ADVISOR_QUESTIONS):
        return HTMLResponse("Campo inválido", status_code=400)
    async with db_session() as db:
        a = await db.get(SalesPipelineAssessment, assessment_id)
        if not a or a.org_id != org_id:
            return HTMLResponse("Avaliação não encontrada", status_code=404)
        answers = dict(a.answers or {})
        answers[field] = answer.strip()[:4000]
        a.answers = answers
        a.status = "interview"
        a.proposal = {}
        await db.commit()
    return RedirectResponse("/dashboard/funnels/advisor", status_code=303)


@router.post("/funnels/advisor/{assessment_id}/confirm")
async def funnel_advisor_confirm(request: Request, assessment_id: str, correction: str = Form("")):
    from aios.db.models import SalesPipelineAssessment
    org_id = await _org_filter(request)
    async with db_session() as db:
        a = await db.get(SalesPipelineAssessment, assessment_id)
        if not a or a.org_id != org_id:
            return HTMLResponse("Avaliação não encontrada", status_code=404)
        answers = dict(a.answers or {})
        if correction.strip():
            answers["correction"] = correction.strip()[:4000]
            a.answers = answers
            a.status = "interview"
            a.proposal = {}
        elif all((answers.get(k) or "").strip() for k, _ in _ADVISOR_QUESTIONS):
            a.status = "confirmed"
            a.proposal = _advisor_proposal(answers, a.crm_evidence or {})
        await db.commit()
    return RedirectResponse("/dashboard/funnels/advisor", status_code=303)


@router.post("/funnels/advisor/{assessment_id}/approve")
async def funnel_advisor_approve(request: Request, assessment_id: str):
    from aios.db.models import SalesPipelineAssessment, SalesFunnel
    org_id = await _org_filter(request)
    async with db_session() as db:
        a = await db.get(SalesPipelineAssessment, assessment_id)
        if not a or a.org_id != org_id:
            return HTMLResponse("Avaliação não encontrada", status_code=404)
        if a.status != "confirmed" or not (a.proposal or {}).get("stages"):
            return RedirectResponse("/dashboard/funnels/advisor", status_code=303)
        p = a.proposal
        funnel = SalesFunnel(org_id=org_id, name=p["name"], description=p["description"], pipeline=f"advisor-{a.id[:12]}",
                             extra_data={"stages": p["stages"], "guidance": p["guidance"], "measures": p["measures"], "proposal_evidence": p["evidence"]})
        db.add(funnel)
        await db.flush()
        a.funnel_id = funnel.id
        a.status = "implemented"
        await db.commit()
        funnel_id = funnel.id
    return RedirectResponse(f"/dashboard/funnels/{funnel_id}", status_code=303)


@router.post("/funnels/advisor/{assessment_id}/reject")
async def funnel_advisor_reject(request: Request, assessment_id: str):
    from aios.db.models import SalesPipelineAssessment
    org_id = await _org_filter(request)
    async with db_session() as db:
        a = await db.get(SalesPipelineAssessment, assessment_id)
        if not a or a.org_id != org_id:
            return HTMLResponse("Avaliação não encontrada", status_code=404)
        a.status = "rejected"
        await db.commit()
    return RedirectResponse("/dashboard/funnels", status_code=303)


@router.get("/funnels/{funnel_id}", response_class=HTMLResponse)
async def funnel_detail(request: Request, funnel_id: str):
    org_id = await _org_filter(request)
    from aios.db.models import SalesFunnel, FunnelInsight, CrmDeal
    async with db_session() as db:
        funnel = await db.get(SalesFunnel, funnel_id)
        # 404 rather than 403 on another org's funnel: do not confirm it exists.
        if not funnel or funnel.org_id != org_id:
            return HTMLResponse("<h2>Funil não encontrado</h2>", status_code=404)
        deals = (await db.execute(
            select(CrmDeal).where(CrmDeal.org_id == org_id, CrmDeal.pipeline == funnel.pipeline)
        )).scalars().all()
        insights = (await db.execute(
            select(FunnelInsight).where(FunnelInsight.funnel_id == funnel_id)
            .order_by(FunnelInsight.created_at.desc())
        )).scalars().all()
        stages = _stage_list(funnel)
        funnel.guidance = (funnel.extra_data or {}).get("guidance", {})
        funnel.measures = (funnel.extra_data or {}).get("measures", [])
        st = _funnel_stats(deals)
        funnel.stage_list = stages
        transitions = await _stage_transitions(db, org_id, stages, {d.id for d in deals})
        columns = _columns(stages, deals, transitions)
        orphan_count = sum(len(c["deals"]) for c in columns if "(fora do funil)" in c["stage"])
        return await _render(
            "funnel_detail.html", request, title=funnel.name, funnel=funnel,
            columns=columns, insights=insights, orphan_count=orphan_count,
            total_deals=st["total"], total_value=st["value"],
            won=st["won"], won_value=st["won_value"], win_rate=st["win_rate"],
            open_insights=sum(1 for i in insights if not i.resolved),
        )


@router.post("/funnels/{funnel_id}/insights")
async def funnel_insight_create(
    request: Request, funnel_id: str,
    finding: str = Form(...), recommendation: str = Form(""), stage: str = Form(""),
):
    """Data domain: post a finding. Sales resolves insights rather than editing
    them, so the finding text is only ever written from here."""
    org_id = await _org_filter(request)
    finding = finding.strip()[:4000]
    if not finding:
        return RedirectResponse(f"/dashboard/funnels/{funnel_id}?error=empty", status_code=303)
    from aios.db.models import SalesFunnel, FunnelInsight
    async with db_session() as db:
        funnel = await db.get(SalesFunnel, funnel_id)
        if not funnel or funnel.org_id != org_id:
            return HTMLResponse("<h2>Funil não encontrado</h2>", status_code=404)
        # Drop a stage the ladder does not contain rather than storing a dangling
        # value the board can never render.
        stage_s = stage.strip()[:30]
        stage = stage_s if stage_s in _stage_list(funnel) else ""
        db.add(FunnelInsight(
            org_id=org_id, funnel_id=funnel_id, finding=finding,
            recommendation=recommendation.strip()[:2000], stage=stage, author_type="data",
        ))
        await db.commit()
    return RedirectResponse(f"/dashboard/funnels/{funnel_id}", status_code=303)


@router.post("/funnels/insights/{insight_id}/resolve")
async def funnel_insight_resolve(request: Request, insight_id: str):
    """Sales domain: acknowledge. Marks resolved without touching the Data team's
    text — the audit trail has to survive the reader acting on it."""
    org_id = await _org_filter(request)
    from aios.db.models import FunnelInsight
    async with db_session() as db:
        ins = await db.get(FunnelInsight, insight_id)
        if not ins or ins.org_id != org_id:
            return HTMLResponse("<h2>Achado não encontrado</h2>", status_code=404)
        ins.resolved = True
        await db.commit()
        funnel_id = ins.funnel_id
    return RedirectResponse(f"/dashboard/funnels/{funnel_id}", status_code=303)


# ─── Leads (Prospector → Gerente → SDR) ───
#
# Leads are CrmDeals with source="lead_finder" and the review state in
# extra_data["lead_status"]. One store keeps the kanban, export and SDR handoff
# working; the review fields never leak into the deal columns.

def _lead_rows_sync(org_id: str, limit: int = 1000):
    from aios.db.models import CrmDeal
    from aios.tools.leads import LEAD_SOURCE
    from sqlalchemy import select as _sel
    return _sel(CrmDeal).where(
        CrmDeal.org_id == org_id, CrmDeal.source == LEAD_SOURCE
    ).order_by(CrmDeal.created_at.desc()).limit(limit)


def _lead_filter(rows, q="", status="", batch="", industry="", min_score=0):
    from aios.tools.leads import _matches
    return [d for d in rows if _matches(d, q=q, status=status, batch=batch,
                                        industry=industry, min_score=min_score)]


_BR_UFS = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"]
_BR_AREA_LABELS = {
    "construtoras": "Construtoras", "incorporadoras": "Incorporadoras", "hospitais": "Hospitais",
    "clinicas_medicas": "Clínicas médicas", "odontologicas": "Clínicas odontológicas",
    "laboratorios": "Laboratórios/Imagem", "advocacia": "Escritórios de advocacia",
    "contabilidade": "Escritórios de contabilidade", "arquitetura": "Arquitetura", "engenharia": "Engenharia",
}
_BR_MUNICIPIO_PRESETS = [("João Pessoa", "PB"), ("Cabedelo", "PB"), ("Recife", "PE"), ("Natal", "RN")]


def _split_areas(area) -> list[str]:
    """Normalize area param (str, list, or comma-separated str) to a list."""
    if isinstance(area, (list, tuple, set)):
        return [str(a).strip() for a in area if str(a).strip()]
    s = str(area or "").strip()
    if not s:
        return []
    return [p.strip() for p in s.split(",") if p.strip()]


def _prospect_message(area="", cnae="", uf="PB", municipio="", porte="", qty=20, notes=""):
    """(batch, agent instruction) for the Nova Prospecção form. Empty batch = invalid."""
    import re as _re

    uf = (uf or "PB").strip().upper()
    if uf not in _BR_UFS:
        return "", ""
    qty = max(1, min(20, int(qty or 20)))
    cnae = (cnae or "").strip()
    codes = ""
    label = ""
    slug = ""
    if _re.sub(r"\D", "", cnae) and len(_re.sub(r"\D", "", cnae)) >= 2:
        label, codes, slug = f"CNAE {cnae}", cnae, _re.sub(r"\D", "", cnae)[:7]
    else:
        try:
            from aios.core.br_empresas import CNAE_PRESETS
        except Exception:
            CNAE_PRESETS = {}
        valid = [a for a in _split_areas(area) if a in CNAE_PRESETS]
        if not valid:
            return "", ""
        codes = ", ".join(", ".join(CNAE_PRESETS[a]) for a in valid)
        label = ", ".join(_BR_AREA_LABELS.get(a, a) for a in valid)
        slug = valid[0]
    batch = f"{_re.sub(r'[^a-z0-9]+', '-', slug.lower()).strip('-')}-{uf.lower()}-{datetime.now().strftime('%Y%m%d-%H%M')}"
    text = (
        "Execute a skill Prospector de Leads (leia com read_skill se precisar) para uma nova prospecção.\n"
        f"Lote (batch): {batch}\n"
        f"Área/setor: {label} (CNAE {codes})\n"
        f"UF: {uf}" + (f"\nMunicípio: {municipio.strip()}" if (municipio or "").strip() else "\nMunicípio: todos na UF") + "\n"
        f"Porte: {porte or 'todos'}\n"
        f"Quantidade: até {qty} leads\n"
        + (f"Observações/sinais/exclusões: {notes.strip()}\n" if (notes or "").strip() else "")
        + f"Fluxo multi-fonte, nesta ordem (br_search com limit={qty}): 1) br_search (base própria) p/ shortlist; "
        "salve cada lead verificado IMEDIATAMENTE com lead_save (nunca acumule p/ salvar no fim) e pare ao atingir a quantidade; "
        "2) p/ candidatas sem site/contato, web_search pelo site oficial (\"{empresa} site oficial contato\", \"{empresa} {cidade} telefone whatsapp\") e passe o site ao br_enrich(website=...); "
        "3) br_enrich p/ sócios e contatos do site; 4) http_get p/ confirmar no site; "
        "5) lead_save com batch, score, source_url e confidence de cada contato. "
        "Fontes web diversas valem: site oficial, diretórios do setor, associações, notícias — sempre com URL de evidência. "
        "Verifique status WhatsApp dos telefones quando disponível (active/business/not_found/unknown) e registre na evidência. Não contate ninguém.\n"
        "Ao final, termine exatamente com: lote pronto para revisão"
    )
    return batch, text


async def _seed_prospect_deals(db, org_id, agent_id, *, area="", cnae="", uf="PB", municipio="", porte="", qty=20, batch=""):
    """Deterministically seed up to qty leads from the own BR base (br_search
    equivalent server-side) so the list is populated instantly even if the
    agent turn later stalls. Returns [{lead_id, cnpj_raiz, razao_social}]."""
    import re as _re
    import unicodedata

    _seed_areas = _split_areas(area)
    _seed_area_desc = ", ".join(_BR_AREA_LABELS.get(a, a) for a in _seed_areas) if _seed_areas else (cnae or "")

    def _norm(s):
        return "".join(c for c in unicodedata.normalize("NFKD", str(s or "")) if not unicodedata.combining(c)).lower()

    def _digits(s):
        return _re.sub(r"\D", "", str(s or ""))

    prefixes: list[str] = []
    if _digits(cnae) and len(_digits(cnae)) >= 2:
        prefixes = [_digits(cnae)]
    else:
        try:
            from aios.core.br_empresas import CNAE_PRESETS
        except Exception:
            return []
        for a in _split_areas(area):
            for code in CNAE_PRESETS.get(a, ()):
                d = _digits(code)
                if d:
                    prefixes.append(d)
    if not prefixes:
        return []
    try:
        from sqlalchemy import or_ as _or

        from aios.core.br_empresas import (
            EI_NATUREZA_CODES, BrContato, BrEmpresa, is_ei_empresa, is_spe_shell,
        )
        from aios.db.models import CrmDeal
        from aios.tools.br_enrich import _cnpj_matriz as _matriz
        from aios.tools.leads import LEAD_SOURCE
    except Exception:
        return []
    uf_u = (uf or "PB").strip().upper()
    # SQL-first pool: CNAE digit-prefix in SQL, bigger companies first.
    # (Old fetch-2000-alphabetical biased seeds to numeric/early names.)
    _dig = func.replace(func.replace(func.replace(
        func.replace(BrEmpresa.cnae_principal, "-", ""), "/", ""), ".", ""), " ", "")
    stmt = (
        select(BrEmpresa)
        .where(BrEmpresa.is_active.is_(True), func.upper(BrEmpresa.uf) == uf_u,
               _or(*[_dig.like(f"{p}%") for p in prefixes]),
               _or(BrEmpresa.natureza_juridica.is_(None),
                   BrEmpresa.natureza_juridica.notin_(EI_NATUREZA_CODES)))
        .order_by(BrEmpresa.capital_social_cents.desc(), BrEmpresa.razao_social)
        .limit(600)
    )
    if porte:
        stmt = stmt.where(BrEmpresa.porte == porte)
    muni_q = _norm(municipio)
    if muni_q:
        # Geographic accuracy: pre-filter in SQL by normalized first token
        # (stored municipios are accent-folded uppercase), exact-confirm in
        # Python below. Without this, the capital-ordered pool crowds out
        # companies from the requested city entirely.
        _mf = muni_q.split()[0].upper()
        stmt = stmt.where(func.upper(BrEmpresa.municipio).like(f"{_mf}%"))
    rows = (await db.execute(stmt)).scalars().all()
    rows = [r for r in rows if not is_ei_empresa(r)]
    if muni_q:
        def _muni_match(stored: str) -> bool:
            sm = _norm(stored or "")
            return sm == muni_q or sm.startswith(muni_q + " ")

        rows = [r for r in rows if _muni_match(r.municipio or "")]
    existing = (
        await db.execute(select(CrmDeal).where(CrmDeal.org_id == org_id, CrmDeal.source == LEAD_SOURCE))
    ).scalars().all()
    seen_raizs = {str((d.extra_data or {}).get("cnpj_raiz") or "") for d in existing} - {""}
    seen_emails = {(d.lead_email or "").strip().lower() for d in existing if d.lead_email}
    seen_keys = {
        (((d.extra_data or {}).get("company") or d.lead_name or "").strip().lower(),
         ((d.extra_data or {}).get("website") or "").strip().lower())
        for d in existing
    }
    # Rank by contactability tier, then capital social:
    # tier 3 = reachable now (website field, validated phone, or site
    # public_found e-mail); tier 2 = Receita-cadastral e-mail only;
    # tier 1 = no usable channel.
    _cand_raizs = [r.cnpj_raiz for r in rows]
    _contatos_by_raiz: dict[str, list] = {}
    if _cand_raizs:
        _all_ct = (
            await db.execute(select(BrContato).where(
                BrContato.cnpj_raiz.in_(_cand_raizs), BrContato.status == "active"))
        ).scalars().all()
        for _ct in _all_ct:
            _contatos_by_raiz.setdefault(_ct.cnpj_raiz, []).append(_ct)

    def _shown_website(r) -> str:
        # Credibility rule: a stored website is only displayed with validated
        # proof (a validated contato from a strict-matcher-verified crawl).
        # A bare stored domain may be a namesake's (homonym) site.
        cts = _contatos_by_raiz.get(r.cnpj_raiz, [])
        if any(getattr(c, "validated", None) is True for c in cts):
            return (r.website or "").strip()
        return ""

    def _rank_key(r):
        cts = _contatos_by_raiz.get(r.cnpj_raiz, [])
        # Site-sourced emails count only with a verified official site
        # (_shown_website); cadastral (Receita) emails are trusted.
        site_email = (bool(_shown_website(r))
                      and any(c.tipo == "email" and c.source == "site" and c.confidence == "public_found" for c in cts))
        # Only validated phones count — unvalidated numbers are never listed.
        has_phone = any(c.tipo in ("phone", "whatsapp") and getattr(c, "validated", None) is True for c in cts)
        has_cadastral = any(c.tipo == "email" and c.source == "receita" for c in cts)
        tier = 3 if (_shown_website(r) or has_phone or site_email) else 2 if has_cadastral else 1
        # already-crawled beats raw capital within a tier; operating
        # companies beat SPE project vehicles (similar names: pick the
        # most appropriate first, SPEs still seedable after).
        return (tier, getattr(r, "last_crawled_at", None) is not None,
                not is_spe_shell(r.razao_social or ""), int(r.capital_social_cents or 0))

    rows = sorted(rows, key=_rank_key, reverse=True)
    seeded = []
    for r in rows:
        if len(seeded) >= max(1, min(20, int(qty or 20))):
            break
        if r.cnpj_raiz in seen_raizs:
            continue  # global dedupe by raiz — never reseed the same company
        contatos = _contatos_by_raiz.get(r.cnpj_raiz, [])
        # Strict email rule (mirrors phone/website): cadastral (Receita)
        # emails count; site-sourced emails count only when the official
        # site is verified (website shown).
        website = _shown_website(r)
        if not website and not (r.website or "").strip():
            # No verified site yet: discover the official site from public
            # sources (razao/CNPJ/cidade candidates) and validate the
            # record's contatos against it.
            try:
                from aios.tools.br_enrich import _apply_phone_validation, _discover_website_page, _pick_disc_email
                _rec_email = _pick_disc_email([c.valor for c in contatos if c.tipo == "email" and c.source == "receita"])
                _rec_phones = [c.valor for c in contatos if c.tipo in ("phone", "whatsapp")]
                page = await _discover_website_page(
                    r.razao_social or "", str(r.cnpj_raiz or ""), _rec_email,
                    municipio=r.municipio or "", phones=_rec_phones)
            except Exception:
                page = None
            if page:
                c_dicts = [{"tipo": c.tipo, "valor": c.valor, "source": c.source} for c in contatos]
                _apply_phone_validation(
                    c_dicts, [page], r.razao_social or "",
                    str(r.cnpj_raiz or ""), r.municipio or "",
                    extra_verified=bool(page.get("phone_match") or page.get("domain_match")))
                for c, d in zip(contatos, c_dicts):
                    if "validated" in d:
                        setattr(c, "validated", bool(d["validated"]))
                if not (r.website or "").strip():
                    r.website = page["url"]
                website = _shown_website(r)
        emails = [c for c in contatos if c.tipo == "email" and c.confidence != "catchall"
                  and (c.source == "receita" or (c.source == "site" and bool(website)))]
        emails.sort(key=lambda c: 0 if c.source == "receita" else 1)
        # Strict: only validated phones (proven on the verified official site)
        # may be listed; everything else stays hidden (no phone shown).
        phones = [c for c in contatos if c.tipo in ("phone", "whatsapp") and getattr(c, "validated", None) is True]
        phones.sort(key=lambda c: 0 if c.tipo == "whatsapp" else 1)
        email = emails[0].valor if emails else ""
        phone = phones[0].valor if phones else ""
        if not (email or phone or website):
            continue
        if email and email.lower() in seen_emails:
            continue
        key = ((r.razao_social or "").strip().lower(), website.lower())
        if website and key in seen_keys:
            continue
        wa_note = ""
        _wa = next((c for c in phones if getattr(c, "whatsapp", None) is True), None)
        if _wa is not None:
            wa_note = " WhatsApp ativo" + (" (Business)" if getattr(_wa, "whatsapp_business", None) else "") + "."
        # Fit score reflects only the deterministic ICP filters that matched.
        # Contact availability is tracked separately so a reachable company
        # cannot look like a stronger ICP fit merely because it has more data.
        score = 30 + (15 if muni_q else 0) + (20 if porte else 0)
        research_completeness = min(
            100, (25 if website else 0) + (25 if email else 0)
            + (30 if phone else 0) + (20 if contatos else 0)
        )
        deal = CrmDeal(
            org_id=org_id, lead_name=r.razao_social, lead_email=email or "", lead_phone=phone or "",
            stage="prospection", score=score, source=LEAD_SOURCE, agent_id=agent_id,
            extra_data={
                "company": r.razao_social, "website": website,
                "industry": f"CNAE {r.cnae_principal}", "location": f"{r.municipio}/{r.uf}",
                "company_size": r.porte, "lead_status": "new", "batch": batch,
                "icp": f"Seed base BR {_seed_area_desc}/{uf_u}",
                "source_url": website or f"https://brasilapi.com.br/api/cnpj/v1/{_matriz(r.cnpj_raiz)}",
                "notes": f"Seed automático da base BR própria (Receita/CNAE {r.cnae_principal}). Contato via cache compartilhado.{wa_note} Agente enriquece/atualiza a seguir.",
                "found_by_agent_id": agent_id, "seed": True, "cnpj_raiz": r.cnpj_raiz,
                "capital_social_cents": int(r.capital_social_cents or 0),
                "cnae_principal": r.cnae_principal, "cnaes_secundarios": list(r.cnaes_secundarios or []),
                "situacao": r.situacao,
                "research_completeness_score": research_completeness,
                "enrichment": {"status": "pending", "attempts": 0},
                "br_contatos": [
                    {
                        "tipo": c.tipo, "valor": c.valor, "confidence": c.confidence,
                        "source": c.source, "source_url": c.source_url or "",
                        "whatsapp": c.whatsapp if isinstance(getattr(c, "whatsapp", None), bool) else None,
                        "whatsapp_business": c.whatsapp_business if isinstance(getattr(c, "whatsapp_business", None), bool) else None,
                    }
                    for c in contatos
                ],
            },
        )
        db.add(deal)
        seeded.append({"lead_id": None, "cnpj_raiz": r.cnpj_raiz, "razao_social": r.razao_social, "_deal": deal})
    await db.flush()
    for s in seeded:
        s["lead_id"] = s.pop("_deal").id
    return seeded


@router.get("/leads", response_class=HTMLResponse)
async def leads_page(request: Request, q: str = "", status: str = "",
                     batch: str = "", industry: str = "", min_score: int = 0,
                     prospect: str = "", handoff: str = ""):
    org_id = await _org_filter(request)
    async with db_session() as db:
        rows = (await db.execute(_lead_rows_sync(org_id))).scalars().all()
        agents = (await db.execute(
            select(Agent).where(
                Agent.org_id == org_id, Agent.agent_type == "sdr", Agent.status == "active"
            ).order_by(Agent.name)
        )).scalars().all()
    leads = _lead_filter(rows, q, status, batch, industry, min_score)
    counts: dict[str, int] = {}
    for d in rows:
        s = (d.extra_data or {}).get("lead_status", "new")
        counts[s] = counts.get(s, 0) + 1
    batches = sorted({(d.extra_data or {}).get("batch", "") for d in rows} - {""})
    industries = sorted({(d.extra_data or {}).get("industry", "") for d in rows} - {""})
    try:
        from aios.core.br_empresas import CNAE_PRESETS as _PRESETS
    except Exception:
        _PRESETS = {}
    areas = [(k, _BR_AREA_LABELS.get(k, k), ", ".join(v)) for k, v in _PRESETS.items()]
    return await _render(
        "leads.html", request, title="Leads — Prospecção",
        leads=leads, counts=counts, batches=batches, industries=industries,
        agents=agents, q=q, status=status, batch=batch, industry=industry,
        min_score=min_score, total=len(rows), prospect=prospect,
        handoff=handoff,
        areas=areas, ufs=_BR_UFS, municipio_presets=_BR_MUNICIPIO_PRESETS,
    )


def _selected_ids(raw: str) -> list[str]:
    return [i.strip() for i in (raw or "").split(",") if i.strip()]


@router.post("/leads/send")
async def leads_send(request: Request, ids: str = Form(""), sdr_agent_id: str = Form("")):
    org_id = await _org_filter(request)
    wanted = set(_selected_ids(ids))
    if not wanted:
        return RedirectResponse("/dashboard/leads", status_code=303)
    from aios.db.models import Agent as _Ag, CrmDeal
    from aios.tools.leads import LEAD_SOURCE
    from aios.governance.ocp import SharedTask, record_org_event, transition_task

    actor_id = str(getattr(request.state, "user_id", "") or "") or "dashboard"
    tasks_to_dispatch: list[tuple[SharedTask, str]] = []
    async with db_session() as db:
        sdr_rows = (await db.execute(
            select(_Ag).where(
                _Ag.org_id == org_id, _Ag.agent_type == "sdr", _Ag.status == "active"
            ).order_by(_Ag.name, _Ag.id)
        )).scalars().all()
        from aios.core.orchestrator import _agent_has_model
        sdr_rows = [agent for agent in sdr_rows if _agent_has_model(agent)]
        sdr_by_id = {a.id: a for a in sdr_rows}
        selected_sdr = sdr_by_id.get(sdr_agent_id) if sdr_agent_id else None
        if sdr_agent_id and selected_sdr is None:
            return RedirectResponse("/dashboard/leads?handoff=invalid-sdr", status_code=303)
        rows = (await db.execute(
            select(CrmDeal).where(CrmDeal.org_id == org_id,
                                  CrmDeal.source == LEAD_SOURCE,
                                  CrmDeal.id.in_(wanted)).with_for_update()
        )).scalars().all()
        if {d.id for d in rows} != wanted:
            return RedirectResponse("/dashboard/leads?handoff=missing-lead", status_code=303)

        # Resolve every owner before changing any lead. An omitted SDR is only
        # unambiguous when the lead already has an active SDR or this org has
        # exactly one active SDR.
        assignments: list[tuple[CrmDeal, _Ag]] = []
        for deal in rows:
            extra = dict(deal.extra_data or {})
            if extra.get("lead_status") == "rejected":
                return RedirectResponse("/dashboard/leads?handoff=rejected-lead", status_code=303)
            if extra.get("lead_status") == "sent_to_sdr" and extra.get("sdr_task_id"):
                existing_task = await db.get(SharedTask, str(extra["sdr_task_id"]))
                if existing_task and str(existing_task.org_id) == str(org_id):
                    if existing_task.status == "ready" and existing_task.owner_type == "agent":
                        # Same durable task, retry dispatch after a Redis outage.
                        tasks_to_dispatch.append((existing_task, org_id))
                    continue
                # The lead points to a task that no longer exists. Recreate it
                # below and replace the stale task id in the same DB transaction.
                extra["lead_status"] = "approved"
                extra.pop("sdr_task_id", None)
                deal.extra_data = extra
            if extra.get("lead_status") != "approved":
                return RedirectResponse("/dashboard/leads?handoff=needs-approval", status_code=303)
            sdr = selected_sdr or sdr_by_id.get(str(deal.agent_id or ""))
            if sdr is None and len(sdr_rows) == 1:
                sdr = sdr_rows[0]
            if sdr is None:
                return RedirectResponse("/dashboard/leads?handoff=select-sdr", status_code=303)
            assignments.append((deal, sdr))

        for deal, sdr in assignments:
            extra = dict(deal.extra_data or {})
            lead_context = {
                "lead_id": deal.id,
                "name": deal.lead_name,
                "company": extra.get("company", ""),
                "email": deal.lead_email,
                "phone": deal.lead_phone,
                "website": extra.get("website", ""),
                "industry": extra.get("industry", ""),
                "location": extra.get("location", ""),
                "fit_score": deal.score,
                "icp": extra.get("icp", ""),
                "batch": extra.get("batch", ""),
                "source_url": extra.get("source_url", ""),
                "field_evidence": extra.get("field_evidence", {}),
                "research_notes": extra.get("notes", ""),
            }
            task = SharedTask(
                org_id=org_id,
                title=f"Qualificar lead: {deal.lead_name or extra.get('company') or deal.id}"[:255],
                objective=(
                    "Analise o lead abaixo para o ICP e devolva: (1) qualificado, pesquisa necessária ou rejeitado; "
                    "(2) justificativa baseada somente nas evidências fornecidas; (3) dados que faltam; "
                    "(4) próximo passo recomendado; (5) rascunho curto de primeira abordagem, se houver base suficiente. "
                    "Não envie mensagens, não altere estágio/valor do CRM e não prometa nada ao prospect. "
                    "Qualquer contato externo exige aprovação humana separada."
                ),
                status="triage",
                priority=3,
                owner_type="agent",
                owner_id=sdr.id,
                expected_deliverable=(
                    "Resultado de qualificação com justificativa e evidências, dados faltantes, "
                    "próximo passo recomendado e um rascunho não enviado."
                ),
                inputs={"lead": lead_context, "lead_id": deal.id, "source": "dashboard.leads.send"},
            )
            db.add(task)
            await db.flush()
            transition_task(task, "ready", "human", actor_id, "lead approved for internal SDR qualification")
            extra.update({
                "lead_status": "sent_to_sdr",
                "assigned_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                "sdr_task_id": task.id,
            })
            deal.extra_data = extra
            deal.agent_id = sdr.id
            from aios.core import crm_service

            await crm_service.update_deal(
                db,
                org_id,
                deal.id,
                stage="mql",
                agent_id=sdr.id,
                extra_data=extra,
                changed_by=actor_id,
                changed_by_type="human",
                actor_id=actor_id,
            )
            record_org_event(
                db,
                org_id=org_id,
                event_type="lead.sdr_task_created",
                actor_type="human",
                actor_id=actor_id,
                entity_type="shared_task",
                entity_id=task.id,
                payload={"lead_id": deal.id, "sdr_agent_id": sdr.id},
            )
            tasks_to_dispatch.append((task, org_id))
        await db.commit()

    # Persist the handoff before queueing work. If Redis is unavailable, the
    # task remains visible as ready for an operator to retry from OCP.
    from aios.api.ocp import _dispatch_task_if_agent

    if not tasks_to_dispatch:
        return RedirectResponse("/dashboard/leads?handoff=already", status_code=303)
    all_queued = True
    for task, task_org_id in tasks_to_dispatch:
        all_queued = await _dispatch_task_if_agent(task, task_org_id) and all_queued
    result = "queued" if all_queued else "queue-unavailable"
    return RedirectResponse(f"/dashboard/leads?handoff={result}", status_code=303)


@router.post("/leads/review")
async def leads_review(request: Request, ids: str = Form(""), status: str = Form("approved")):
    if status not in ("approved", "rejected"):
        return RedirectResponse("/dashboard/leads", status_code=303)
    org_id = await _org_filter(request)
    wanted = set(_selected_ids(ids))
    if wanted:
        from aios.db.models import CrmDeal
        from aios.tools.leads import LEAD_SOURCE
        async with db_session() as db:
            rows = (await db.execute(
                select(CrmDeal).where(CrmDeal.org_id == org_id,
                                      CrmDeal.source == LEAD_SOURCE,
                                      CrmDeal.id.in_(wanted))
            )).scalars().all()
            for d in rows:
                ex = dict(d.extra_data or {})
                ex["lead_status"] = status
                d.extra_data = ex
            await db.commit()
    return RedirectResponse("/dashboard/leads", status_code=303)


@router.post("/leads/delete")
async def leads_delete(request: Request, ids: str = Form("")):
    org_id = await _org_filter(request)
    wanted = set(_selected_ids(ids))
    if wanted:
        from sqlalchemy import delete as _delete

        from aios.db.models import CrmDeal
        from aios.tools.leads import LEAD_SOURCE

        async with db_session() as db:
            await db.execute(
                _delete(CrmDeal).where(
                    CrmDeal.org_id == org_id,
                    CrmDeal.source == LEAD_SOURCE,
                    CrmDeal.id.in_(wanted),
                )
            )
            await db.commit()
    return RedirectResponse("/dashboard/leads", status_code=303)


@router.get("/leads/export")
async def leads_export(request: Request, q: str = "", status: str = "",
                       batch: str = "", industry: str = "", min_score: int = 0):
    import csv
    import io
    org_id = await _org_filter(request)
    async with db_session() as db:
        rows = (await db.execute(_lead_rows_sync(org_id, 5000))).scalars().all()
    leads = _lead_filter(rows, q, status, batch, industry, min_score)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id", "name", "company", "email", "phone", "website", "industry",
                "location", "company_size", "fit_score", "research_completeness_score", "status", "batch", "icp",
                "source_url", "notes", "created_at"])
    for d in leads:
        ex = d.extra_data or {}
        w.writerow([d.id, d.lead_name, ex.get("company", ""), d.lead_email,
                    d.lead_phone, ex.get("website", ""), ex.get("industry", ""),
                    ex.get("location", ""), ex.get("company_size", ""), d.score,
                    ex.get("research_completeness_score", ""),
                    ex.get("lead_status", "new"), ex.get("batch", ""), ex.get("icp", ""),
                    ex.get("source_url", ""), ex.get("notes", ""),
                    d.created_at.isoformat() if d.created_at else ""])
    out.seek(0)
    filename = f"leads_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return StreamingResponse(
        io.BytesIO(out.getvalue().encode()), media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


async def _revalidate_seed_leads(db) -> dict:
    """Re-check every stored prospect deal (source == LEAD_SOURCE) against
    the strict rules: lead_email counts only if cadastral (Receita) or
    site-sourced on a verified site; lead_phone only if validated=True in
    the base; extra website only if the site is verified (any validated
    contato for the raiz). Invalid fields are cleared/replaced.
    Returns {"checked", "emails_cleared", "emails_replaced",
    "phones_cleared", "phones_replaced", "websites_cleared"}."""
    import re as _re

    from aios.core.br_empresas import BrContato
    from aios.db.models import CrmDeal
    from aios.tools.leads import LEAD_SOURCE

    def _num(v: str) -> str:
        d = _re.sub(r"\D", "", v or "")
        return d[2:] if d.startswith("55") and len(d) > 11 else d

    deals = (await db.execute(
        select(CrmDeal).where(CrmDeal.source == LEAD_SOURCE)
    )).scalars().all()
    raizes = {str((d.extra_data or {}).get("cnpj_raiz") or "") for d in deals} - {""}
    contatos_by_raiz: dict[str, list] = {}
    if raizes:
        # Prod base holds millions of contatos — fetch only this batch's raizes.
        ct_rows = (await db.execute(
            select(BrContato).where(BrContato.status == "active",
                                   BrContato.cnpj_raiz.in_(raizes))
        )).scalars().all()
        for c in ct_rows:
            contatos_by_raiz.setdefault(str(c.cnpj_raiz or ""), []).append(c)
    out = {"checked": 0, "emails_cleared": 0, "emails_replaced": 0,
           "phones_cleared": 0, "phones_replaced": 0, "websites_cleared": 0}
    for row in deals:
        out["checked"] += 1
        raiz = str((row.extra_data or {}).get("cnpj_raiz") or "")
        cts = contatos_by_raiz.get(raiz, [])
        site_ok = any(getattr(c, "validated", None) is True for c in cts)
        valid_emails = [c for c in cts if c.tipo == "email" and c.confidence != "catchall"
                        and (c.source == "receita" or (c.source == "site" and site_ok))]
        valid_phones = [c for c in cts if c.tipo in ("phone", "whatsapp")
                        and getattr(c, "validated", None) is True]
        if _num(row.lead_phone or "") not in {_num(c.valor or "") for c in valid_phones}:
            new_phone = valid_phones[0].valor if valid_phones else ""
            if new_phone != (row.lead_phone or ""):
                row.lead_phone = new_phone
                out["phones_cleared" if not new_phone else "phones_replaced"] += 1
        if (row.lead_email or "").strip() not in {c.valor for c in valid_emails}:
            new_email = valid_emails[0].valor if valid_emails else ""
            if new_email != (row.lead_email or ""):
                row.lead_email = new_email
                out["emails_cleared" if not new_email else "emails_replaced"] += 1
        ex = row.extra_data or {}
        if (ex.get("website") or "").strip() and not site_ok:
            ex = dict(ex)
            ex["website"] = ""
            row.extra_data = ex
            out["websites_cleared"] += 1
    return out


@router.post("/leads/prospect")
async def leads_prospect(request: Request, area: list[str] = Form([]), cnae: str = Form(""),
                         uf: str = Form("PB"), municipio_preset: str = Form(""),
                         municipio: str = Form(""), porte: str = Form(""),
                         qty: int = Form(20), notes: str = Form("")):
    org_id = await _org_filter(request)
    batch, text = _prospect_message(area, cnae, uf, municipio or municipio_preset, porte, qty, notes)
    if not batch:
        return RedirectResponse("/dashboard/leads?prospect=error-invalid", status_code=303)
    from aios.db.models import Agent as _Ag, Conversation, Message

    async with db_session() as db:
        orch = (
            await db.execute(
                select(_Ag).where(
                    _Ag.org_id == org_id, _Ag.agent_type == "orchestrator", _Ag.status == "active"
                ).order_by(_Ag.created_at)
            )
        ).scalars().all()
        from aios.core.orchestrator import _agent_has_model
        orch = next((agent for agent in orch if _agent_has_model(agent)), None)
        if orch is None:
            return RedirectResponse("/dashboard/leads?prospect=error-no-orchestrator", status_code=303)
        seeded = await _seed_prospect_deals(
            db, org_id, orch.id, area=area, cnae=cnae, uf=uf,
            municipio=municipio or municipio_preset, porte=porte, qty=qty, batch=batch,
        )
        if seeded:
            # CRITICAL: persist seeds before the session closes (db_session
            # does not autocommit; without this the deals roll back and the
            # enrich job finds an empty batch forever).
            await db.commit()
        if seeded:
            text += (
                f"\nSeed determinístico já inserido ({len(seeded)} leads da base própria): "
                + "; ".join(f"{s['cnpj_raiz']} {s['razao_social']} lead_id={s['lead_id']}" for s in seeded)
                + "\nPara cada seed: br_enrich(cnpj_raiz, website=site_descoberto_se_houver) e atualize o lead com "
                "crm_update_deal(lead_email/lead_phone/score/notes) — NÃO crie duplicado. "
                "Complete até a quantidade com novas empresas se o seed foi menor."
            )
        conv = msg = None
        if not seeded:
            # No base coverage: the agent turn runs the full web-discovery flow.
            # With seeds, the deterministic enrich job (+ chained deep-dive) runs instead.
            conv = Conversation(org_id=org_id, agent_id=orch.id, channel="web", external_id=f"leads-prospect:{batch}")
            db.add(conv)
            await db.flush()
            msg = Message(conversation_id=conv.id, role="user", content=text, org_id=org_id)
            db.add(msg)
            await db.commit()
            await db.refresh(msg)
    job = None
    if msg is not None:
        from aios.core.dead_letter import write_dlq
        from aios.tasks.queue import enqueue_task

        turn = {"message_id": msg.id, "conversation_id": conv.id, "text": text,
                "org_id": org_id, "user_id": getattr(request.state, "user_id", "") or ""}
        job = await enqueue_task("aios.tasks.jobs.conversation_turn_job", turn, _job_id=f"conv-turn:{msg.id}")
        if job is None:
            await write_dlq(direction="outbound", channel_type="api",
                            job_name="aios.tasks.jobs.conversation_turn_job",
                            payload={"args": [turn], "kwargs": {}}, error="enqueue failed: redis unavailable",
                            org_id=org_id, conversation_id=conv.id)
    prospect_queued = True
    if seeded:
        try:
            from aios.tasks.queue import enqueue_job

            await enqueue_job("br_enrich_leads_job", {
                "org_id": org_id, "batch": batch, "agent_id": orch.id,
                "user_id": getattr(request.state, "user_id", "") or "",
            })
        except Exception as exc:
            prospect_queued = False
            from aios.core.dead_letter import write_dlq

            await write_dlq(
                direction="outbound", channel_type="prospect_enrichment",
                job_name="br_enrich_leads_job",
                payload={"args": [{
                    "org_id": org_id, "batch": batch, "agent_id": orch.id,
                    "user_id": getattr(request.state, "user_id", "") or "",
                }], "kwargs": {}},
                error=f"prospect enrichment enqueue failed: {str(exc)[:400]}",
                org_id=org_id,
            )
    state = "started" if prospect_queued else "queue-unavailable"
    return RedirectResponse(f"/dashboard/leads?batch={batch}&prospect={state}", status_code=303)


@router.get("/leads/prospect-status")
async def leads_prospect_status(request: Request, batch: str = ""):
    """Progress of one prospecting batch for the UI progress bar.
    Phases: searching (agent web flow, no seeds yet) -> enriching
    (deterministic job, ETA from observed rate) -> deep_dive (LLM turn)
    -> done. Org-scoped."""
    org_id = await _org_filter(request)
    batch = (batch or "").strip()
    if not batch:
        return JSONResponse({"batch": "", "phase": "unknown", "pct": 0, "total": 0,
                             "enriched": 0, "eta_seconds": None, "elapsed_seconds": 0})
    from aios.core.br_empresas import _now
    from aios.db.models import Conversation, CrmDeal, Message
    from aios.tools.leads import LEAD_SOURCE

    async with db_session() as db:
        rows = (
            await db.execute(
                select(CrmDeal)
                .where(
                    CrmDeal.org_id == org_id,
                    CrmDeal.source == LEAD_SOURCE,
                    CrmDeal.extra_data["batch"].as_string() == batch,
                )
                .order_by(CrmDeal.created_at)
            )
        ).scalars().all()
        mine = rows
        convs = (
            await db.execute(
                select(Conversation).where(
                    Conversation.org_id == org_id,
                    Conversation.channel == "web",
                    Conversation.external_id.in_([f"leads-decode:{batch}", f"leads-prospect:{batch}"]),
                )
            )
        ).scalars().all()
        conv_ids = [c.id for c in convs]
        assistant_done = False
        batch_start = None
        if conv_ids:
            msgs = (
                await db.execute(select(Message).where(Message.conversation_id.in_(conv_ids)))
            ).scalars().all()
            assistant_done = any(m.role == "assistant" for m in msgs)
            _u = [m.created_at for m in msgs if m.role == "user" and m.created_at]
            batch_start = min(_u) if _u else None
        # Historical durations (user->assistant) for ETA in phases without an
        # observable per-deal rate (agent-only search / deep-dive).
        hist: dict[str, list[float]] = {"leads-prospect:": [], "leads-decode:": []}
        hist_convs = (
            await db.execute(
                select(Conversation).where(
                    Conversation.org_id == org_id, Conversation.channel == "web",
                    Conversation.external_id.like("leads-%"),
                ).order_by(Conversation.created_at.desc()).limit(40)
            )
        ).scalars().all()
        if hist_convs:
            by_conv: dict[str, dict[str, object]] = {}
            for _m in (
                await db.execute(select(Message).where(
                    Message.conversation_id.in_([c.id for c in hist_convs])))
            ).scalars().all():
                slot = by_conv.setdefault(str(_m.conversation_id), {})
                cur = slot.get(_m.role)
                if cur is None or (_m.created_at and _m.created_at < cur):
                    slot[_m.role] = _m.created_at
            for _c in hist_convs:
                slot = by_conv.get(str(_c.id), {})
                u, a = slot.get("user"), slot.get("assistant")
                if u and a and a > u:
                    for pref in hist:
                        if (_c.external_id or "").startswith(pref):
                            hist[pref].append((a - u).total_seconds())
    total = len(mine)
    enriched = sum(1 for d in mine if (
        (d.extra_data or {}).get("enrichment", {}).get("status") == "complete"
        or ((d.extra_data or {}).get("enriched_at") and not (d.extra_data or {}).get("enrichment"))
    ))
    failed = sum(1 for d in mine if (d.extra_data or {}).get("enrichment", {}).get("status") == "failed")
    now = _now()
    started = mine[0].created_at if mine else batch_start
    elapsed = int((now - started).total_seconds()) if started else 0

    def _hist_eta(pref: str):
        vals = sorted(hist.get(pref) or [])
        if not vals:
            return None
        median = vals[len(vals) // 2]
        return max(0, int(median - elapsed))

    if total == 0:
        phase = "done" if assistant_done else "searching"
        pct = 100 if assistant_done else 10
        eta = 0 if assistant_done else _hist_eta("leads-prospect:")
    elif enriched + failed < total:
        phase, pct = "enriching", round((enriched + failed) / total * 100)
        eta = (int(elapsed / enriched * (total - enriched)) if enriched and elapsed
               else _hist_eta("leads-prospect:"))
    elif assistant_done:
        phase, pct, eta = "done", 100, 0
    else:
        phase, pct, eta = "deep_dive", 90, _hist_eta("leads-decode:")
    return JSONResponse({
        "batch": batch, "phase": phase, "pct": pct, "total": total,
        "enriched": enriched, "failed": failed, "eta_seconds": eta, "elapsed_seconds": max(elapsed, 0),
    })


@router.get("/crm", response_class=HTMLResponse)
async def crm_page(request: Request, q: str = "", agent_id: str = "", pipeline: str = "", sort: str = ""):
    org_id = await _org_filter(request)
    from aios.db.models import CrmDeal, Organization, Agent as _Ag, PendingAction
    async with db_session() as db:
        org = await db.get(Organization, org_id)
        crm_enabled = False
        if org:
            d = org.extra_data or {}
            crm_enabled = bool(d.get("crm_enabled") or d.get("plan") in ("unlimited","enterprise") or (d.get("trial") and d.get("plan")=="pro"))
            # monitoramas superadmin tem sempre
            from aios.api.deps import get_dashboard_user
            try:
                u = await get_dashboard_user(request)
                if u and u.role=="superadmin":
                    crm_enabled = True
            except Exception:
                pass
        deals = []
        by_stage: dict[str, int] = {}
        total_value = 0.0
        total_cost = 0.0
        stats: dict[str, object] = {"total":0,"by_stage":by_stage,"total_value":total_value,"total_cost":total_cost,"total_cost_brl":0.0,"truncated":False}
        pending = []
        agents = (await db.execute(select(_Ag).where(_Ag.org_id==org_id).order_by(_Ag.name))).scalars().all()
        pipeline_stats: dict[str, dict[str, float | None]] = {}

        # Always load this org's own deals. The kanban board and the stat cards
        # used to sit behind `crm_enabled`, so an org without the paid flag got
        # nothing but the upsell banner and no view of its own pipeline at all.
        # Read access to your own CRM is not the paid feature; the agents
        # operating it are. _load_pipeline_stats below is shared by both.
        _query = select(CrmDeal).where(CrmDeal.org_id == org_id)
        deals = (await db.execute(_query.limit(200))).scalars().all()
        # Display-only normalization: legacy board stages fold into canonical
        # six for columns/stats. Read session never commits, so rows persist
        # unchanged until the stage migration script runs.
        from aios.core.crm_service import canonical_stage as _canon_stage

        for _d in deals:
            _d.stage = _canon_stage(_d.stage)
        stats["truncated"] = len(deals) >= 200
        for _d in deals:
            by_stage[_d.stage] = by_stage.get(_d.stage, 0) + 1
            total_value += _d.value or 0
            total_cost += _d.cost_usd or 0  # column is cost_usd
        stats["total"] = len(deals)
        stats["total_value"] = total_value
        stats["total_cost"] = total_cost
        stats["total_cost_brl"] = round(total_cost * 5.5, 2)
        if deals:
            _pf: dict[str, dict[str, float | None]] = {}
            for _d in deals:
                _pn = _d.pipeline or "default"
                _pf.setdefault(
                    _pn,
                    {"prospection": 0, "mql": 0, "sql": 0, "opportunity": 0,
                     "closed_won": 0, "closed_lost": 0, "total_value": 0.0},
                )
                _pf[_pn][_d.stage] = (_pf[_pn].get(_d.stage) or 0) + 1
                _pf[_pn]["total_value"] = (_pf[_pn].get("total_value") or 0) + (_d.value or 0)
            for _pn, _v in _pf.items():
                _won, _lost = _v.get("closed_won", 0) or 0, _v.get("closed_lost", 0) or 0
                _closed = _won + _lost
                _v["conversion"] = round(_won / _closed * 100, 1) if _closed else None
                # Needs the audit trail for "ever reached MQL"; a point-in-time
                # stage count reports nonsense as the pipeline advances.
                _v["mql_to_won"] = None
                _v["mql_sample"] = _v.get("mql", 0) or 0
            pipeline_stats = _pf
        if deals:
            pipelines = sorted({d.pipeline or "default" for d in deals})
        else:
            pipelines = ["default"]
        for d in deals:
            if d.agent_id:
                d.agent = next((a for a in agents if a.id == d.agent_id), None)
        # Agent-operated CRM is the paid feature, so the HITL queue and the
        # ranked next-actions list stay behind the flag. The board and the
        # pipeline totals above do not: reading your own CRM is not the upsell.
        if crm_enabled:
            pending = (await db.execute(select(PendingAction).where(PendingAction.org_id==org_id, PendingAction.status=="pending").order_by(PendingAction.created_at.desc()).limit(20))).scalars().all()
            from aios.core.signals import rank_queue
            queue = [{"id": r["deal"].id, "name": r["deal"].lead_name or r["deal"].lead_email, "phone": r["deal"].lead_phone, "stage": r["deal"].stage, "timing": r["timing"], "reasons": r["reasons"]} for r in rank_queue(deals, 10)]
        else:
            queue = []
            pipelines = ["default"]
        # C9: Load custom field definitions per pipeline from org.extra_data
        custom_fields = {}
        if org and org.extra_data:
            custom_fields = org.extra_data.get("crm_custom_fields", {})
        from aios.core.sales_goals import current_month, month_progress
        goal_progress = await month_progress(db, org_id)
        return await _render("crm.html", request, title="CRM IA", crm_enabled=crm_enabled, deals=deals, stats=stats, pending=pending, agents=agents, q=q, agent_id=agent_id, queue=queue, pipelines=pipelines, pipeline=pipeline, sort=sort, pipeline_stats=pipeline_stats, custom_fields=custom_fields, goal_progress=goal_progress, current_month=current_month())


@router.post("/crm/goals")
async def crm_goal_save(request: Request):
    org_id = await _org_filter(request)
    form = await request.form()
    try:
        target = max(0.0, float(form.get("target_brl", 0)))
    except (TypeError, ValueError):
        target = 0.0
    from aios.core.sales_goals import set_goal, current_month
    async with db_session() as db:
        await set_goal(db, org_id, current_month(), target, created_by=getattr(request.state, "user_id", None))
    return RedirectResponse("/dashboard/crm#goals", status_code=303)


@router.get("/sales-reports/{report_id}", response_class=HTMLResponse)
async def weekly_sales_report_page(request: Request, report_id: str):
    org_id = await _org_filter(request)
    from aios.db.models import WeeklySalesReport, WeeklySalesRecommendation
    async with db_session() as db:
        report = (await db.execute(select(WeeklySalesReport).where(WeeklySalesReport.id == report_id,
            WeeklySalesReport.org_id == org_id))).scalar_one_or_none()
        if report is None:
            raise HTTPException(status_code=404, detail="Relatório não encontrado")
        recs = (await db.execute(select(WeeklySalesRecommendation).where(
            WeeklySalesRecommendation.report_id == report.id, WeeklySalesRecommendation.org_id == org_id
        ).order_by(WeeklySalesRecommendation.created_at))).scalars().all()
        return await _render("weekly_sales_report.html", request, title="Relatório semanal de vendas", report=report, recommendations=recs)


@router.get("/sales-reports/{report_id}/pdf")
async def weekly_sales_report_pdf(request: Request, report_id: str):
    org_id = await _org_filter(request)
    from aios.core.weekly_sales_report import render_pdf
    from aios.db.models import WeeklySalesReport, WeeklySalesRecommendation
    async with db_session() as db:
        report = (await db.execute(select(WeeklySalesReport).where(WeeklySalesReport.id == report_id,
            WeeklySalesReport.org_id == org_id))).scalar_one_or_none()
        if report is None:
            raise HTTPException(status_code=404, detail="Relatório não encontrado")
        recs = (await db.execute(select(WeeklySalesRecommendation).where(
            WeeklySalesRecommendation.report_id == report.id, WeeklySalesRecommendation.org_id == org_id))).scalars().all()
        from aios.config import settings
        url = f"{settings.app_url.rstrip('/')}/dashboard/sales-reports/{report.id}"
        pdf = render_pdf(report.payload, [{"title": r.title, "evidence": r.evidence, "action": r.action} for r in recs], url)
    return StreamingResponse(iter([pdf]), media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="relatorio-vendas-{report.week_start:%Y-%m-%d}.pdf"'})


@router.post("/sales-reports/{report_id}/recommendations/{recommendation_id}")
async def weekly_sales_recommendation_review(request: Request, report_id: str, recommendation_id: str):
    org_id = await _org_filter(request)
    form = await request.form()
    from aios.db.models import WeeklySalesRecommendation
    async with db_session() as db:
        rec = (await db.execute(select(WeeklySalesRecommendation).where(
            WeeklySalesRecommendation.id == recommendation_id, WeeklySalesRecommendation.report_id == report_id,
            WeeklySalesRecommendation.org_id == org_id))).scalar_one_or_none()
        if rec is None:
            raise HTTPException(status_code=404, detail="Sugestão não encontrada")
        rec.tried = form.get("tried") == "yes"
        rec.outcome = str(form.get("outcome", ""))[:2000]
        await db.commit()
    return RedirectResponse(f"/dashboard/sales-reports/{report_id}", status_code=303)

@router.post("/crm/enable")
async def crm_enable(request: Request):
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import Organization
        org = await db.get(Organization, org_id)
        if org:
            data = dict(org.extra_data or {})
            data["crm_enabled"] = True
            org.extra_data = data
            await db.commit()
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.post("/crm/create")
async def crm_create(request: Request, lead_name: str = Form(...), lead_email: str = Form(""), lead_phone: str = Form(""), value: float = Form(0), agent_id: str = Form(""), pipeline: str = Form("default"), score: int = Form(0)):
    org_id = await _org_filter(request)
    form = await request.form()
    from aios.db.models import Organization
    async with db_session() as db:
        org = await db.get(Organization, org_id)
        if not org:
            return RedirectResponse("/dashboard/crm", status_code=303)
        # C9: collect custom fields for this pipeline
        custom_defs = (org.extra_data or {}).get("crm_custom_fields", {}).get(pipeline or "default", [])
        extra = {}
        for field_def in custom_defs:
            key = field_def.get("key")
            if key and form.get(key):
                extra[key] = form.get(key)
        from aios.core import crm_service

        d, _created = await crm_service.create_deal(
            db, org_id, lead_name=lead_name, lead_email=lead_email, lead_phone=lead_phone,
            stage="prospection", value=value, agent_id=agent_id or None,
            pipeline=pipeline or "default", score=score, extra_data=extra,
            source="dashboard", changed_by_type="human")
        # Bridge to ARVO: new deal -> detection/audit peer. Enqueue shares the
        # domain transaction so commit publishes both or neither.
        try:
            from aios.integrations.arvo.publisher import enqueue_outbox
            await enqueue_outbox(
                "deal.created",
                {"org_id": org_id, "deal_id": d.id, "lead_name": lead_name,
                 "value": value, "stage": "prospection", "pipeline": pipeline or "default"},
                business_trace_id=d.id, idempotency_key=f"deal.created:{d.id}",
                session=db,
            )
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(
                "arvo outbox enqueue failed; deal.created event will not be published: %s", type(e).__name__
            )
            raise
        await db.commit()
        await db.refresh(d)
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.post("/crm/{deal_id}/move")
async def crm_move(request: Request, deal_id: str, stage: str = Form(...)):
    org_id = await _org_filter(request)
    from aios.core import crm_service
    from aios.db.models import CrmDeal
    async with db_session() as db:
        d = await db.get(CrmDeal, deal_id)
        # Canonical six stages (aliases fold in service). Human moves are
        # direct-audited via service — version + stage event, no approval.
        canon = crm_service.normalize_stage(stage)
        if d and d.org_id==org_id and canon:
            old_stage = d.stage
            actor_id = ""
            try:
                from aios.api.deps import get_dashboard_user

                _u = await get_dashboard_user(request)
                actor_id = str(getattr(_u, "id", "") or "")
            except Exception:
                actor_id = ""
            d, _changed = await crm_service.update_deal(
                db, org_id, deal_id, stage=canon, changed_by=actor_id or None,
                changed_by_type="human", actor_id=actor_id)
            try:
                from aios.integrations.arvo.publisher import enqueue_outbox
                await enqueue_outbox(
                    "deal.stage_changed",
                    {"org_id": org_id, "deal_id": d.id, "old_stage": old_stage,
                     "new_stage": canon, "value": d.value},
                    business_trace_id=d.id, idempotency_key=f"deal.stage:{d.id}:{canon}",
                    session=db,
                )
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(
                    "arvo outbox enqueue failed; deal.stage_changed event will not be published: %s", type(e).__name__
                )
                raise
            await db.commit()
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.post("/crm/{deal_id}/delete")
async def crm_delete(request: Request, deal_id: str):
    org_id = await _org_filter(request)
    from aios.core import crm_service
    from aios.db.models import CrmDeal
    async with db_session() as db:
        d = await db.get(CrmDeal, deal_id)
        if d and d.org_id==org_id:
            # versions/interactions FK-block a bare delete on Postgres.
            await crm_service.delete_deal(db, org_id, deal_id)
            await db.commit()
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.get("/crm/approve/{pid}")
async def crm_approve(request: Request, pid: str):
    from aios.core.approval import approval_manager
    from aios.api.deps import get_dashboard_user
    from aios.db.backend import db_session
    from aios.db.models import PendingAction
    u = await get_dashboard_user(request)
    org_id = await _org_filter(request)
    # This route had no org check whatsoever, so any logged-in tenant could
    # approve any other tenant's pending action by guessing its id.
    async with db_session() as db:
        pa = await db.get(PendingAction, pid)
        if not pa or pa.org_id != org_id:
            return HTMLResponse("<h2>Ação não encontrada</h2>", status_code=404)
    await approval_manager.approve(pid, decided_by=u.id if u else "dashboard", org_id=org_id)
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.post("/crm/approve_edit/{pid}")
async def crm_approve_edit(request: Request, pid: str):
    from aios.core.approval import approval_manager
    from aios.api.deps import get_dashboard_user
    from aios.db.backend import db_session
    from aios.db.models import PendingAction
    u = await get_dashboard_user(request)
    org_id = await _org_filter(request)
    form = await request.form()
    async with db_session() as db:
        pa = await db.get(PendingAction, pid)
        # org check: a pending action from another org must be invisible here.
        if pa and pa.org_id == org_id and pa.status == "pending":
            new_args = dict(pa.tool_args or {})
            if form.get("stage"):
                new_args["stage"] = form.get("stage")
            if form.get("notes") is not None:
                new_args["notes"] = form.get("notes")
            pa.tool_args = new_args
            await db.commit()
        else:
            # Do not fall through and approve it anyway.
            return HTMLResponse("<h2>Ação não encontrada</h2>", status_code=404)
    await approval_manager.approve(pid, decided_by=u.id if u else "dashboard", org_id=org_id)
    return RedirectResponse("/dashboard/crm", status_code=303)


@router.get("/crm/reject/{pid}")
async def crm_reject(request: Request, pid: str):
    from aios.core.approval import approval_manager
    from aios.api.deps import get_dashboard_user
    org_id = await _org_filter(request)
    from aios.db.backend import db_session
    from aios.db.models import PendingAction
    async with db_session() as db:
        pa = await db.get(PendingAction, pid)
        if not pa or pa.org_id != org_id:
            return HTMLResponse("<h2>Ação não encontrada</h2>", status_code=404)
    u = await get_dashboard_user(request)
    await approval_manager.reject(pid, decided_by=u.id if u else "dashboard", org_id=org_id)
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.get("/crm/export")
async def crm_export(request: Request, q: str = "", agent_id: str = "", pipeline: str = "", sort: str = ""):
    """C2: Export CSV 1-click com mesmos filtros do kanban"""
    import csv, io
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import CrmDeal
        query = select(CrmDeal).where(CrmDeal.org_id==org_id)
        if agent_id:
            query = query.where(CrmDeal.agent_id==agent_id)
        if pipeline:
            query = query.where(CrmDeal.pipeline==pipeline)
        if q:
            query = query.where((CrmDeal.lead_name.ilike(f"%{q}%")) | (CrmDeal.lead_email.ilike(f"%{q}%")) | (CrmDeal.lead_phone.ilike(f"%{q}%")))
        if sort == "value_desc":
            query = query.order_by(CrmDeal.value.desc())
        elif sort == "value_asc":
            query = query.order_by(CrmDeal.value.asc())
        elif sort == "score_desc":
            query = query.order_by(CrmDeal.score.desc())
        else:
            query = query.order_by(CrmDeal.updated_at.desc())
        deals = (await db.execute(query.limit(5000))).scalars().all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "lead_name", "lead_email", "lead_phone", "stage", "value", "score", "probability", "close_date", "pipeline", "agent", "source", "created_at", "updated_at", "notes"])
    # Resolve every agent in one query: db.get() per row made the export O(deals)
    # round-trips, which is minutes of latency on a large pipeline.
    agent_ids = {d.agent_id for d in deals if d.agent_id}
    agent_names = {}
    if agent_ids:
        for ag in (await db.execute(select(Agent).where(Agent.id.in_(agent_ids)))).scalars().all():
            agent_names[ag.id] = ag.name
    for d in deals:
        agent_name = agent_names.get(d.agent_id, "") if d.agent_id else ""
        writer.writerow([d.id, d.lead_name, d.lead_email, d.lead_phone, d.stage, d.value, d.score, d.probability, d.close_date.isoformat() if d.close_date else "", d.pipeline, agent_name, d.source, d.created_at.isoformat() if d.created_at else "", d.updated_at.isoformat() if d.updated_at else "", (d.extra_data or {}).get("notes","")])
    output.seek(0)
    filename = f"crm_export_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return StreamingResponse(io.BytesIO(output.getvalue().encode()), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={filename}"})

@router.get("/crm/{deal_id}/detail", response_class=HTMLResponse)
async def crm_deal_detail(request: Request, deal_id: str):
    """C6+C7: Deal detail modal - history (CrmDealVersion) + notes"""
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import CrmDeal, CrmDealVersion, Agent
        deal = await db.get(CrmDeal, deal_id)
        if not deal or deal.org_id != org_id:
            return HTMLResponse("Deal não encontrado", status_code=404)
        
        # Load version history
        versions = (await db.execute(
            select(CrmDealVersion).where(CrmDealVersion.deal_id==deal_id).order_by(CrmDealVersion.created_at.desc())
        )).scalars().all()

        agent_name = ""
        if deal.agent_id:
            ag = await db.get(Agent, deal.agent_id)
            agent_name = ag.name if ag else ""

        notes = (deal.extra_data or {}).get("notes", "")

        # CRM 360: account/contact/timeline visibility (read-only, no schema change)
        account = contact = None
        account_link = contact_link = None
        interactions = []
        try:
            from aios.core.crm_intelligence import find_account_for_deal_with_meta, find_contact_for_deal_with_meta, InteractionEvent

            account, account_link = await find_account_for_deal_with_meta(db, deal)
            contact, contact_link = await find_contact_for_deal_with_meta(db, deal)
            q = select(InteractionEvent).where(InteractionEvent.org_id == org_id, InteractionEvent.deal_id == deal_id)
            interactions = (await db.execute(q.order_by(InteractionEvent.occurred_at.desc()).limit(30))).scalars().all()
        except Exception:
            pass

        # C9: Load custom field definitions for this deal's pipeline
        org = await db.get(Organization, org_id)
        if not org:
            return RedirectResponse("/dashboard/crm", status_code=303)
        custom_fields = (org.extra_data or {}).get("crm_custom_fields", {}).get(deal.pipeline or "default", [])

        return await _render(
            "crm_deal_detail.html", request, title=f"Deal {deal_id[:8]}", deal=deal, versions=versions,
            agent_name=agent_name, notes=notes, custom_fields=custom_fields,
            account=account, contact=contact, interactions=interactions,
            account_link=account_link, contact_link=contact_link,
        )

@router.post("/crm/{deal_id}/notes")
async def crm_deal_notes(request: Request, deal_id: str):
    """C7: Append notes to deal"""
    org_id = await _org_filter(request)
    form = await request.form()
    note = fstr(form, "note", "")
    if not note:
        return RedirectResponse("/dashboard/crm", status_code=303)
    async with db_session() as db:
        from aios.db.models import CrmDeal
        deal = await db.get(CrmDeal, deal_id)
        if deal and deal.org_id == org_id:
            extra = dict(deal.extra_data or {})
            existing = extra.get("notes", "")
            timestamp = datetime.now().strftime("%d/%m %H:%M")
            extra["notes"] = (existing + "\n" if existing else "") + f"[{timestamp}] {note}"
            deal.extra_data = extra
            await db.commit()
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.post("/crm/{deal_id}/custom-fields")
async def crm_deal_custom_fields(request: Request, deal_id: str):
    """C9: Save custom field values on deal"""
    org_id = await _org_filter(request)
    form = await request.form()
    async with db_session() as db:
        from aios.db.models import CrmDeal, Organization
        deal = await db.get(CrmDeal, deal_id)
        if not deal or deal.org_id != org_id:
            return RedirectResponse("/dashboard/crm", status_code=303)
        
        # Get field definitions for this pipeline
        org = await db.get(Organization, org_id)
        if not org:
            return RedirectResponse("/dashboard/crm", status_code=303)
        custom_defs = (org.extra_data or {}).get("crm_custom_fields", {}).get(deal.pipeline or "default", [])
        
        extra = dict(deal.extra_data or {})
        for field_def in custom_defs:
            key = field_def.get("key")
            if key and form.get(key) is not None:
                extra[key] = form.get(key)
        deal.extra_data = extra
        await db.commit()
    return RedirectResponse("/dashboard/crm", status_code=303)

@router.get("/crm/custom-fields", response_class=HTMLResponse)
async def crm_custom_fields(request: Request):
    """C9: Configure custom fields per pipeline"""
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import Organization
        org = await db.get(Organization, org_id)
        custom_fields = (org.extra_data or {}).get("crm_custom_fields", {}) if org else {}
        pipelines = custom_fields.keys() if custom_fields else ["default"]
    return await _render("crm_custom_fields.html", request, title="Campos Custom CRM", custom_fields=custom_fields, pipelines=pipelines)

@router.post("/crm/custom-fields")
async def crm_custom_fields_save(request: Request):
    """C9: Save custom field definitions per pipeline"""
    org_id = await _org_filter(request)
    form = await request.form()
    pipeline = form.get("pipeline", "default")
    # Parse fields from form: field_0_key, field_0_label, field_0_type, field_1_key...
    fields = []
    i = 0
    while True:
        key = form.get(f"field_{i}_key")
        if not key:
            break
        label = form.get(f"field_{i}_label", key)
        ftype = form.get(f"field_{i}_type", "text")
        required = form.get(f"field_{i}_required") == "on"
        fields.append({"key": key, "label": label, "type": ftype, "required": required})
        i += 1
    async with db_session() as db:
        from aios.db.models import Organization
        org = await db.get(Organization, org_id)
        if org:
            extra = dict(org.extra_data or {})
            cf = extra.get("crm_custom_fields", {})
            cf[pipeline] = fields
            extra["crm_custom_fields"] = cf
            org.extra_data = extra
            await db.commit()
    return RedirectResponse("/dashboard/crm/custom-fields", status_code=303)

@router.post("/crm/merge")
async def crm_merge(request: Request):
    """C8: Merge deals duplicados por lead_email"""
    org_id = await _org_filter(request)
    form = await request.form()
    lead_email = fstr(form, "lead_email", "")
    keep_strategy = form.get("keep_strategy", "oldest")
    if not lead_email:
        return RedirectResponse("/dashboard/crm", status_code=303)
    async with db_session() as db:
        from aios.core import crm_service

        await crm_service.merge_deals(db, org_id, lead_email, keep_strategy=str(keep_strategy or "oldest"))
        await db.commit()
    return RedirectResponse("/dashboard/crm", status_code=303)

def _dashboard_is_founder(user, org) -> bool:
    if org is None or user is None:
        return False
    return (org.extra_data or {}).get("founder_user_id") == user.id or getattr(user, "role", "") == "owner"


async def _dashboard_knowledge_actor(db, user):
    from aios.governance.ocp import DepartmentMember
    from aios.tools.rag_search import resolve_granted_record_ids

    deps_rows = (
        await db.execute(
            select(DepartmentMember.department_id).where(
                DepartmentMember.org_id == user.org_id, DepartmentMember.user_id == user.id
            )
        )
    ).scalars().all()
    try:
        grants = await resolve_granted_record_ids(user.org_id, user.id, db=db)
    except Exception:
        logger.warning("dashboard knowledge grants resolution failed; fail_closed", exc_info=True)
        grants = set()
    org = await db.get(Organization, user.org_id)
    return {
        "actor_org_id": user.org_id,
        "actor_departments": {d for d in deps_rows if d},
        "is_founder": _dashboard_is_founder(user, org),
        "granted_record_ids": grants,
        "org": org,
    }


@router.get("/knowledge", response_class=HTMLResponse)
async def knowledge_page(request: Request):
    from aios.api.deps import get_dashboard_user
    from aios.api.knowledge import KNOWLEDGE_RECORD_SCAN_LIMIT
    from aios.governance.knowledge import KnowledgeGrant, KnowledgeRecord, can_retrieve, knowledge_citation

    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard/login", status_code=303)
    try:
        offset = int(request.query_params.get("offset", 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = int(request.query_params.get("limit", 50))
    except (TypeError, ValueError):
        limit = 50
    offset = max(offset, 0)
    limit = min(max(limit, 1), 100)
    org_id = user.org_id
    async with db_session() as db:
        actor = await _dashboard_knowledge_actor(db, user)
        rows = (
            await db.execute(
                select(KnowledgeRecord)
                .where(KnowledgeRecord.org_id == org_id)
                .order_by(KnowledgeRecord.created_at.desc(), KnowledgeRecord.id.desc())
                .limit(KNOWLEDGE_RECORD_SCAN_LIMIT + 1)
            )
        ).scalars().all()
        visible_rows = []
        for r in rows:
            allowed, reason = can_retrieve(
                r,
                actor_org_id=actor["actor_org_id"],
                actor_departments=actor["actor_departments"],
                is_founder=actor["is_founder"],
                granted_record_ids=actor["granted_record_ids"],
            )
            if allowed:
                visible_rows.append((r, reason))
        knowledge_truncated = len(rows) > KNOWLEDGE_RECORD_SCAN_LIMIT
        if knowledge_truncated:
            sentinel_id = rows[-1].id
            visible_rows = [(r, reason) for r, reason in visible_rows if r.id != sentinel_id]
        knowledge_total = len(visible_rows)
        visible = []
        for r, reason in visible_rows[offset : offset + limit]:
            grants = (
                await db.execute(
                    select(KnowledgeGrant).where(
                        KnowledgeGrant.org_id == org_id,
                        KnowledgeGrant.record_id == r.id,
                        KnowledgeGrant.revoked_at.is_(None),
                    )
                )
            ).scalars().all()
            active_grants = [g for g in grants if g.expires_at is None or g.expires_at >= datetime.now(timezone.utc).replace(tzinfo=None)]
            visible.append({
                "record": r,
                "citation": knowledge_citation(r),
                "grant_count": len(active_grants),
                "grantee_ids": [g.user_id for g in active_grants],
                "access_reason": reason,
            })
    return await _render(
        "knowledge.html",
        request,
        title="Base Conhecimento Governada",
        records=visible,
        knowledge_total=knowledge_total,
        knowledge_truncated=knowledge_truncated,
        knowledge_scan_limit=KNOWLEDGE_RECORD_SCAN_LIMIT,
        knowledge_offset=offset,
        knowledge_limit=limit,
        is_founder=actor["is_founder"],
    )


@router.post("/knowledge/ingest", response_class=HTMLResponse)
async def knowledge_ingest(request: Request):
    from aios.api.deps import get_dashboard_user
    from aios.governance.knowledge import CLASSIFICATIONS, KNOWLEDGE_KINDS, KnowledgeRecord, validate_provenance

    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard/login", status_code=303)
    form = await request.form()
    file = ffile(form, "file")
    title = fstr(form, "title")
    source_type = fstr(form, "source_type") or "upload"
    source_id = fstr(form, "source_id")
    classification = fstr(form, "classification") or "internal"
    kind = fstr(form, "kind") or "statement"
    department_id = fstr(form, "department_id") or None
    async with db_session() as db:
        org = await db.get(Organization, user.org_id)
    is_founder = _dashboard_is_founder(user, org)
    if not file or not title or not source_type:
        return await _render(
            "knowledge.html", request, title="Base Conhecimento Governada",
            records=[], is_founder=is_founder,
            error="title, source_type e arquivo são obrigatórios (provenance fail-closed).",
        )
    if kind not in KNOWLEDGE_KINDS or classification not in CLASSIFICATIONS:
        return await _render(
            "knowledge.html", request, title="Base Conhecimento Governada",
            records=[], is_founder=is_founder,
            error="kind/classification inválidos.",
        )
    content = (await file.read()).decode(errors="ignore")[:20000]
    if not content.strip():
        return RedirectResponse("/dashboard/knowledge?error=empty", status_code=303)
    words = content.split()
    chunks, current, size = [], [], 0
    chunk_size = 1200
    for word in words:
        if size + len(word) + 1 > chunk_size and current:
            chunks.append(" ".join(current))
            current, size = [], 0
        current.append(word)
        size += len(word) + 1
    if current:
        chunks.append(" ".join(current))
    chunks = chunks[:50]
    async with db_session() as db:
        org = await db.get(Organization, user.org_id)
        if not _dashboard_is_founder(user, org):
            return await _render(
                "knowledge.html", request, title="Base Conhecimento Governada",
                records=[], is_founder=False,
                error="Apenas founder/owner pode ingerir conhecimento governado.",
            )
        records = []
        for index, chunk in enumerate(chunks):
            record = KnowledgeRecord(
                org_id=user.org_id,
                department_id=department_id,
                title=f"{title} [{index + 1}/{len(chunks)}]",
                content=chunk,
                kind=kind,
                classification=classification,
                source_type=source_type.strip(),
                source_id=source_id.strip(),
                provenance={
                    "ingestion": "dashboard_upload",
                    "filename": file.filename,
                    "chunk_index": index,
                    "chunk_count": len(chunks),
                    "uploaded_by": user.id,
                },
                derived_from=[],
                search_text=chunk,
            )
            problems = validate_provenance(record)
            if problems:
                return await _render(
                    "knowledge.html", request, title="Base Conhecimento Governada",
                    records=[], is_founder=True,
                    error=f"provenance inválida: {', '.join(problems)}",
                )
            db.add(record)
            records.append(record)
        await db.commit()
        from aios.core.agent import invalidate_auto_rag_miss

        invalidate_auto_rag_miss(user.org_id)
        for record in records:
            await db.refresh(record)
        try:
            from aios.core.rag import RAG_STATUS, store_knowledge_vectors
            from aios.core.memory import _embed

            if RAG_STATUS["vector"]:
                await store_knowledge_vectors(records, [_embed(r.content) for r in records])
        except Exception:
            logger.warning("dashboard knowledge vector store failed", exc_info=True)
    return RedirectResponse("/dashboard/knowledge?ingested=1", status_code=303)


@router.post("/knowledge/{record_id}/promote")
async def knowledge_promote(request: Request, record_id: str):
    from aios.api.deps import get_dashboard_user
    from aios.governance.knowledge import KnowledgeRecord, fact_promotion_allowed

    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard/login", status_code=303)
    async with db_session() as db:
        record = await db.get(KnowledgeRecord, record_id)
        org = await db.get(Organization, user.org_id)
        if not record or record.org_id != user.org_id:
            return RedirectResponse("/dashboard/knowledge?error=not_found", status_code=303)
        # Confirmation is the authenticated founder identity, never a form value.
        confirmed = _dashboard_is_founder(user, org)
        if not confirmed:
            return RedirectResponse("/dashboard/knowledge?error=founder_required", status_code=303)
        if not fact_promotion_allowed(record, human_confirmed=confirmed):
            return RedirectResponse("/dashboard/knowledge?error=human_confirm_required", status_code=303)
        record.kind = "fact"
        await db.commit()
    return RedirectResponse("/dashboard/knowledge?promoted=1", status_code=303)

# ─── WhatsApp (Gateway unificado: Evolution engine + wrapper) ───
@router.get("/whatsapp", response_class=HTMLResponse)
async def whatsapp_gateway_page(request: Request, msg: str = ""):
    from aios.core.evolution_api import evo_fetch_instances
    instances = await evo_fetch_instances()
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import ChannelConnection
        chans = (await db.execute(select(ChannelConnection).where(ChannelConnection.channel_type=="evolution", ChannelConnection.org_id==org_id))).scalars().all()
        chan_map = {c.config.get("instance"): c for c in chans if c.config}
    for inst in instances:
        name = inst.get("name") or inst.get("instanceName") or inst.get("instance", {}).get("instanceName","")
        inst["_name"] = name
        inst["_channel"] = chan_map.get(name)
        inst["_state"] = inst.get("state") or inst.get("instance",{}).get("state","")
    # The gateway is shared, so evo_fetch_instances() returns every tenant's
    # instances. Rendering them all disclosed each customer's WhatsApp instance
    # names and state, and handed over the exact names the /evolution/{name}
    # routes act on. Show only this org's.
    if not settings.internal_mode:
        mine = {c.config.get("instance") for c in chans if c.config}
        instances = [i for i in instances if i.get("_name") in mine]
    gateway = {"mode": "unificado"}
    return await _render("whatsapp_instances.html", request, title="WhatsApp", instances=instances, chan_map=chan_map, gateway=gateway, msg=msg)


@router.post("/whatsapp/draft-send")
async def whatsapp_draft_send(
    request: Request,
    instance: str = Form(...),
    to: str = Form(...),
    text: str = Form(...),
    provider: str = Form("baileys"),
):
    """Create a pending approval for a WhatsApp outbound draft (Option A)."""
    from aios.db.models import PendingAction
    from aios.api.deps import get_dashboard_user
    from aios.core.audit import log_audit

    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard/login", status_code=303)
    org_id = await _org_filter(request)
    # verify instance belongs to org
    async with db_session() as db:
        from aios.db.models import ChannelConnection
        rows = (await db.execute(
            select(ChannelConnection).where(
                ChannelConnection.org_id == org_id,
                ChannelConnection.channel_type == "evolution",
            )
        )).all()
        owned = any((r.config or {}).get("instance") == instance for r in rows)
        if not owned:
            return RedirectResponse("/dashboard/whatsapp?error=instance_not_found", status_code=303)
        pa = PendingAction(
            org_id=org_id,
            agent_id="",
            conversation_id="",
            tool_name="whatsapp_send_draft",
            tool_args={
                "instance": instance,
                "to": to,
                "text": text[:4000],
                "provider": provider if provider in ("baileys", "cloud") else "baileys",
                "_draft_source": "dashboard",
            },
            context_summary=f"WhatsApp outbound draft para {to} (instância {instance}). Mensagem: {text[:120]}",
            status="pending",
        )
        db.add(pa)
        await db.flush()
        await log_audit(db, org_id, "whatsapp.draft.created", "pending_action",
                        user_id=user.id, resource_id=pa.id,
                        details={"instance": instance, "to": to})
        await db.commit()
    return RedirectResponse("/dashboard/approvals?status=pending", status_code=303)

# ─── Evolution Instances (legado: redirect p/ WhatsApp unificado) ───

@router.get("/whatsapp/risco", response_class=HTMLResponse)
async def whatsapp_risk_page(request: Request):
    """Ban-risk overview for unofficial (Baileys) WhatsApp.

    Only reports risk for instances this org actually owns, and only for the
    unofficial route — Meta Cloud API is an official channel and does not carry
    this class of risk.
    """
    from aios.core.whatsapp.anti_ban.signals import gather_counts

    org_id = await _org_filter(request)
    # Auto provider switch: flip channels to Meta when their Baileys
    # instance risk rises, back to Baileys when it falls below threshold.
    from aios.core.whatsapp.provider_switch import evaluate_provider_switches
    try:
        await evaluate_provider_switches(org_id)
    except Exception:
        logger.warning("provider switch evaluation failed", exc_info=True)
    async with db_session() as db:
        rows = (await db.execute(
            select(ChannelConnection).where(
                ChannelConnection.org_id == org_id,
                ChannelConnection.channel_type == "evolution",
                ChannelConnection.is_active == True,
            )
        )).scalars().all()

    cards = []
    for ch in rows:
        cfg = ch.config or {}
        if cfg.get("provider", "baileys") != "baileys":
            continue  # Meta Cloud API is not exposed to unofficial-route risk
        instance = cfg.get("instance") or ch.id
        card = await _risk_card(org_id, instance)
        card["label"] = ch.label
        card["channel_id"] = ch.id
        cards.append(card)

    cards.sort(key=lambda c: c["score"], reverse=True)

    contacts = []
    try:
        from aios.db.models import WhatsappContact

        async with db_session() as db:
            contacts = (await db.execute(
                select(WhatsappContact)
                .where(WhatsappContact.org_id == org_id)
                .order_by(WhatsappContact.updated_at.desc())
                .limit(25)
            )).scalars().all()
    except Exception:
        contacts = []

    totals = await gather_counts(org_id, None, days=7)

    worst = max((c["score"] for c in cards), default=0)
    level = "green" if worst < 40 else "yellow" if worst < 70 else "red"
    return await _render(
        "whatsapp_risk.html", request, title="Risco de ban",
        cards=cards, contacts=contacts, totals=totals,
        worst=worst, level=level,
    )


async def _risk_card(org_id: str, instance: str) -> dict:
    from aios.core.whatsapp.anti_ban.dashboard_data import instance_report

    connected = True
    try:
        from aios.core.evolution_api import evo_fetch_instances

        for inst in await evo_fetch_instances():
            name = inst.get("name") or inst.get("instanceName")
            if name == instance:
                connected = inst.get("connectionStatus") == "open"
                break
    except Exception:
        connected = True
    return await instance_report(org_id, instance, connected=connected)


@router.get("/evolution", response_class=HTMLResponse)
async def evolution_page(request: Request):
    from aios.core.evolution_api import evo_fetch_instances
    instances = await evo_fetch_instances()
    # map to channels
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import ChannelConnection
        chans = (await db.execute(select(ChannelConnection).where(ChannelConnection.channel_type=="evolution", ChannelConnection.org_id==org_id))).scalars().all()
        chan_map = {c.config.get("instance"): c for c in chans if c.config}
    # enrich instances with channel link
    for inst in instances:
        name = inst.get("name") or inst.get("instanceName") or inst.get("instance", {}).get("instanceName","")
        inst["_name"] = name
        inst["_channel"] = chan_map.get(name)
        inst["_state"] = inst.get("state") or inst.get("instance",{}).get("state","")
    return RedirectResponse("/dashboard/whatsapp", status_code=302)

@router.post("/evolution/create")
async def evolution_create(request: Request, instanceName: str = Form(...), agent_id: str = Form(""), team_id: str = Form(""), provider: str = Form("baileys")):
    org_id = await _org_filter(request)
    name = "".join(c for c in instanceName.lower().strip() if c.isalnum() or c in "-_") or "inst01"
    # Gateway wrapper roteia provider
    provider = (provider or "baileys").lower()
    if provider in ("coexistence","cloud"):
        from aios.core.whatsapp.provider.factory import get_provider
        p = get_provider("coexistence" if provider=="coexistence" else "cloud")
        res = await p.create_instance(name)
    else:
        from aios.core.evolution_api import evo_create_instance
        res = await evo_create_instance(name)
    if res.get("ok"):
        # auto-cria canal Evolution vinculado
        from aios.db.models import ChannelConnection
        from aios.config import settings
        async with db_session() as db:
            ch = ChannelConnection(org_id=org_id, label=f"WhatsApp {name}", channel_type="evolution", config={"server_url": settings.evolution_server_url, "api_key": settings.evolution_api_key, "instance": name}, agent_id=agent_id or None, team_id=team_id or None, is_active=True)
            from aios.core.secrets import encrypt_channel_config
            ch.config = encrypt_channel_config(ch.config)
            db.add(ch)
            await db.commit()
    return RedirectResponse("/dashboard/whatsapp", status_code=303)

@router.get("/evolution/{name}/connect")
async def evolution_connect_page(request: Request, name: str):
    if not await _evolution_owned(request, name):
        return HTMLResponse("<h2>Instância não encontrada</h2>", status_code=404)
    from aios.core.evolution_api import evo_connect, evo_status
    conn = await evo_connect(name)
    st = await evo_status(name)
    from fastapi.responses import JSONResponse
    return JSONResponse({"connect": conn, "status": st})

async def _evolution_owned(request: Request, name: str) -> bool:
    """Is this Evolution instance name bound to the caller's org?

    The Evolution gateway is shared by every tenant and `name` arrives in the
    URL, so without this any authenticated user could restart, log out, read the
    pairing QR of, or DELETE another customer's WhatsApp instance.
    """
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import ChannelConnection

        rows = (
            await db.execute(
                select(ChannelConnection).where(
                    ChannelConnection.org_id == org_id,
                    ChannelConnection.channel_type == "evolution",
                )
            )
        ).scalars().all()
    return any((c.config or {}).get("instance") == name for c in rows)


@router.get("/evolution/{name}/qrcode")
async def evolution_qrcode(request: Request, name: str):
    if not await _evolution_owned(request, name):
        return HTMLResponse("<h2>Instância não encontrada</h2>", status_code=404)
    from aios.core.evolution_api import evo_connect
    data = await evo_connect(name)
    # evolution returns base64 qrcode in data
    from fastapi.responses import JSONResponse
    return JSONResponse(data)

@router.post("/evolution/{name}/logout")
async def evolution_logout(request: Request, name: str):
    if not await _evolution_owned(request, name):
        return HTMLResponse("<h2>Instância não encontrada</h2>", status_code=404)
    from aios.core.evolution_api import evo_logout
    await evo_logout(name)
    return RedirectResponse("/dashboard/evolution", status_code=303)

@router.post("/evolution/{name}/delete")
async def evolution_delete(request: Request, name: str):
    if not await _evolution_owned(request, name):
        return HTMLResponse("<h2>Instância não encontrada</h2>", status_code=404)
    from aios.core.evolution_api import evo_delete
    await evo_delete(name)
    # remove canal
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import ChannelConnection
        chans = (await db.execute(select(ChannelConnection).where(ChannelConnection.channel_type=="evolution"))).scalars().all()
        for c in chans:
            if c.config.get("instance")==name and c.org_id==org_id:
                await db.delete(c)
        await db.commit()
    return RedirectResponse("/dashboard/evolution", status_code=303)

@router.post("/evolution/{name}/restart")
async def evolution_restart(request: Request, name: str):
    if not await _evolution_owned(request, name):
        return HTMLResponse("<h2>Instância não encontrada</h2>", status_code=404)
    from aios.core.evolution_api import evo_restart
    await evo_restart(name)
    return RedirectResponse("/dashboard/evolution", status_code=303)

# ─── Settings (API Keys per org) ───

@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    org_id = await _org_filter(request)
    from aios.core.org_settings import ALLOWED_KEYS, all_org_secrets, mask_key
    async with db_session() as db:
        from aios.db.models import Organization
        org = await db.get(Organization, org_id)
        secrets: dict[str, str] = {}
        weekly_report_email = ""
        pending_expiry_days = 7
        proactivity_is_paused = False
        if org and isinstance(org.extra_data, dict):
            from aios.core.home_inbox import proactivity_paused as _pp

            proactivity_is_paused = _pp(org.extra_data)
            secrets = all_org_secrets(org.extra_data)
            weekly_report_email = org.extra_data.get("weekly_report_email", "")
            try:
                pending_expiry_days = int(org.extra_data.get("pending_expiry_days", 7))
                if not 1 <= pending_expiry_days <= 60:
                    pending_expiry_days = 7
            except Exception:
                pending_expiry_days = 7
        masked = {k: mask_key(v) if v else "" for k, v in secrets.items()}
        has_key = {k: bool(secrets.get(k)) for k in ALLOWED_KEYS}

        from aios.core.org_settings import get_org_locale, normalize_locale
        org_locale = get_org_locale(org.extra_data if org else None)
        member_locale = org_locale
        _uid = getattr(request.state, "user_id", "") or ""
        if _uid:
            from aios.db.models import OrganizationMembership as _OM

            _loc = (await db.execute(
                select(_OM.locale).where(_OM.user_id == _uid, _OM.org_id == org_id)
            )).scalar_one_or_none()
            if _loc:
                member_locale = normalize_locale(_loc)

        # Daily agent board. Rendered server-side so the switch shows the real
        # state on load rather than a guess the JS has to fetch and correct.
        from aios.core.workday import org_workday_enabled, should_work_day
        from aios.db.models import Agent

        workday_enabled = org_workday_enabled(org)
        active_agents = (
            await db.execute(
                select(Agent).where(Agent.org_id == org_id, Agent.status == "active")
            )
        ).scalars().all()
        workday_agents = [a for a in active_agents if should_work_day(a)]

    return await _render(
        "settings.html", request, title="Configurações",
        secrets=secrets, masked=masked, has_key=has_key,
        pending_expiry_days=pending_expiry_days,
        workday_enabled=workday_enabled,
        proactivity_paused=proactivity_is_paused,
        workday_agent_count=len(workday_agents),
        workday_active_total=len(active_agents),
        weekly_report_email=weekly_report_email,
        member_locale=member_locale, org_locale=org_locale,
    )


@router.get("/settings/language")
async def settings_language_get(request: Request):
    """Effective server locale for the seed fetch (member -> org -> pt)."""
    org_id = await _org_filter(request)
    from aios.core.org_settings import resolve_locale

    user_id = getattr(request.state, "user_id", "") or ""
    async with db_session() as db:
        loc = await resolve_locale(org_id, user_id or None, db)
    return JSONResponse({"locale": loc})


@router.post("/settings/language")
async def settings_language(request: Request):
    """Persist locale. scope=me (default): membership row. scope=org: org
    default_locale, admin only. Separate from settings/save on purpose:
    that handler rewrites encrypted secrets."""
    org_id = await _org_filter(request)
    form = await request.form()
    from aios.core.org_settings import SUPPORTED_LOCALES, normalize_locale

    raw = (str(form.get("language", "") or "")).strip().lower()
    if raw not in SUPPORTED_LOCALES and not raw.startswith("pt"):
        return JSONResponse({"ok": False, "error": "unsupported language"}, status_code=422)
    lang = normalize_locale(raw)
    scope = (str(form.get("scope", "me") or "me")).strip().lower()
    user_id = getattr(request.state, "user_id", "") or ""
    async with db_session() as db:
        from aios.db.models import Organization, OrganizationMembership, User

        if scope == "org":
            is_admin = False
            if user_id:
                u = await db.get(User, user_id)
                is_admin = bool(u and (getattr(u, "role", "") or "") == "admin")
                if not is_admin:
                    m_role = (await db.execute(
                        select(OrganizationMembership.role).where(
                            OrganizationMembership.user_id == user_id,
                            OrganizationMembership.org_id == org_id,
                        )
                    )).scalar_one_or_none()
                    is_admin = m_role == "admin"
            if not is_admin:
                return JSONResponse({"ok": False, "error": "admin required"}, status_code=403)
            org = await db.get(Organization, org_id)
            if not org:
                return JSONResponse({"ok": False, "error": "org not found"}, status_code=404)
            data = dict(org.extra_data or {})
            data["default_locale"] = lang
            org.extra_data = data
            await db.commit()
            return JSONResponse({"ok": True, "locale": lang, "scope": "org"})
        if not user_id:
            return JSONResponse({"ok": False, "error": "no user"}, status_code=422)
        mrow = (await db.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.user_id == user_id,
                OrganizationMembership.org_id == org_id,
            )
        )).scalar_one_or_none()
        if mrow is None:
            return JSONResponse({"ok": False, "error": "no membership"}, status_code=409)
        mrow.locale = lang
        await db.commit()
        return JSONResponse({"ok": True, "locale": lang, "scope": "me"})


@router.post("/settings/save")
async def settings_save(request: Request):
    org_id = await _org_filter(request)
    form = await request.form()
    from aios.core.org_settings import ALLOWED_KEYS, all_org_secrets
    async with db_session() as db:
        from aios.db.models import Organization
        org = await db.get(Organization, org_id)
        if not org:
            return RedirectResponse("/dashboard/settings", status_code=303)
        data = dict(org.extra_data) if isinstance(org.extra_data, dict) else {}
        data["weekly_report_email"] = (fstr(form, "weekly_report_email", "") or "").strip()
        # Secrets now live encrypted in _secrets_enc. This loop used to assign
        # them into extra_data["secrets"] verbatim, so every API key, SMTP
        # password and service-account JSON an operator typed sat in cleartext
        # and a single DB dump exposed every tenant's credentials.
        from aios.core.secrets import encrypt_secret

        merged = all_org_secrets(data)
        for k in ALLOWED_KEYS:
            val = fstr(form, k)
            if val is not None:
                val = val.strip()
                # The masked placeholder means "unchanged", not "set to dots".
                if val and not val.startswith("\u2022"):
                    merged[k] = val
                elif val == "" and not form.get(f"clear_{k}"):
                    # Password fields render blank (masked placeholder only),
                    # so an untouched save submits "" for them: popping there
                    # wiped saved provider keys on any unrelated save. Only
                    # plain fields (rendered with their value) can be cleared
                    # by blanking; secrets clear via the explicit limpar box.
                    if not any(s in k for s in ("token", "key", "secret", "password")):
                        merged.pop(k, None)
            if form.get(f"clear_{k}"):
                merged.pop(k, None)

        enc = {k: encrypt_secret(v) for k, v in merged.items() if isinstance(v, str) and v}
        if enc:
            data["_secrets_enc"] = enc
        else:
            data.pop("_secrets_enc", None)
        # Purge the cleartext copies of every key that is now encrypted, so a
        # save also migrates the row instead of leaving the secret readable.
        legacy = {
            k: v for k, v in (data.get("secrets") or {}).items()
            if isinstance(v, str) and k not in enc
        }
        if legacy:
            data["secrets"] = legacy
        else:
            data.pop("secrets", None)
        # expiry per org (default 7, 1-60)
        try:
            exp = int(fstr(form, "pending_expiry_days", "7"))
            data["pending_expiry_days"] = exp if 1 <= exp <= 60 else 7
        except Exception:
            data["pending_expiry_days"] = 7
        org.extra_data = data
        await db.commit()
    return RedirectResponse("/dashboard/settings?saved=1", status_code=303)


@router.post("/settings/workday")
async def settings_workday(request: Request):
    """Master switch for the daily agent board.

    Separate from settings/save on purpose: that handler rewrites the secrets
    block, so mixing a one-click switch into it would couple "pause every
    agent" to whatever else happens to be in the form.
    """
    org_id = await _org_filter(request)
    form = await request.form()
    enabled = str(form.get("enabled", "")).lower() in ("1", "true", "on", "yes")
    async with db_session() as db:
        from aios.core.workday import WORKDAY_ENABLED_KEY
        from aios.db.models import Organization

        org = await db.get(Organization, org_id)
        if not org:
            return RedirectResponse("/dashboard/settings", status_code=303)
        data = dict(org.extra_data) if isinstance(org.extra_data, dict) else {}
        data[WORKDAY_ENABLED_KEY] = enabled
        org.extra_data = data
        await db.commit()
    return RedirectResponse(
        f"/dashboard/settings?workday={'1' if enabled else '0'}", status_code=303
    )


@router.post("/settings/proactivity")
async def settings_proactivity(request: Request):
    """Master switch for proactive stall events (crm.deal_stalled).

    Mirror of /settings/workday: its own endpoint so pausing proactive
    wake-ups never couples to the secrets form. enabled=1 unpauses.
    """
    org_id = await _org_filter(request)
    form = await request.form()
    enabled = str(form.get("enabled", "")).lower() in ("1", "true", "on", "yes")
    async with db_session() as db:
        from aios.core.home_inbox import PROACTIVITY_PAUSED_KEY
        from aios.db.models import Organization

        org = await db.get(Organization, org_id)
        if not org:
            return RedirectResponse("/dashboard/settings", status_code=303)
        data = dict(org.extra_data) if isinstance(org.extra_data, dict) else {}
        data[PROACTIVITY_PAUSED_KEY] = not enabled
        org.extra_data = data
        await db.commit()
    return RedirectResponse(
        f"/dashboard/settings?proactivity={'1' if enabled else '0'}", status_code=303
    )


@router.post("/settings/test")
async def settings_test(request: Request):
    from fastapi.responses import JSONResponse
    org_id = await _org_filter(request)
    form = await request.form()
    provider = fstr(form, "provider", "openrouter")
    key_map = {"openrouter": "openrouter_api_key", "openai": "openai_api_key", "anthropic": "anthropic_api_key"}
    skey = key_map.get(provider, "openrouter_api_key")
    test_key = fstr(form, skey)
    if not test_key or test_key.startswith("••••"):
        async with db_session() as db:
            from aios.db.models import Organization
            from aios.core.org_settings import get_org_secret
            org = await db.get(Organization, org_id)
            test_key = get_org_secret(org.extra_data if org else {}, skey) or ""
    # Keys never contain whitespace; a pasted key may carry a wrapped newline.
    test_key = "".join(test_key.split())
    if not test_key:
        return JSONResponse({"ok": False, "error": "Chave vazia"})
    try:
        import httpx

        def _provider_error(r) -> str:
            try:
                msg = r.json().get("error", {}).get("message")
            except Exception:
                msg = None
            return str(msg)[:200] if msg else r.text[:200].strip()

        if provider == "openrouter":
            # /auth/key validates the key itself; /models is public and returns
            # 200 for any (even garbage) bearer, so it cannot test a key.
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get(
                    "https://openrouter.ai/api/v1/auth/key",
                    headers={
                        "Authorization": f"Bearer {test_key}",
                        "HTTP-Referer": "https://github.com/pixor/aios",
                        "X-Title": "AIOS",
                        "User-Agent": "AIOS/1.0",
                    },
                )
                ok = r.status_code == 200
                return JSONResponse({"ok": ok, "status": r.status_code, "error": None if ok else _provider_error(r)})
        elif provider == "openai":
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {test_key}"})
                ok = r.status_code == 200
                return JSONResponse({"ok": ok, "status": r.status_code, "error": None if ok else r.text[:300]})
        elif provider == "anthropic":
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": test_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}, json={"model": "claude-3-haiku-20240307", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]})
                ok = r.status_code in (200, 400)
                if r.status_code == 401:
                    return JSONResponse({"ok": False, "status": 401, "error": "Chave inválida"})
                return JSONResponse({"ok": ok, "status": r.status_code, "error": None if ok else r.text[:300]})
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)})
    return JSONResponse({"ok": False, "error": "provider desconhecido"})


# ─── Org Switcher (superadmin only) ───

@router.get("/switch-org")
async def switch_org_bare(request: Request):
    """Org switcher form submits ?org_id= here (and JS jumps straight to
    /switch-org/{id}); bare submit previously 404'd."""
    target = (request.query_params.get("org_id") or "").strip()
    if target:
        return RedirectResponse(f"/dashboard/switch-org/{target}", status_code=303)
    return RedirectResponse("/dashboard", status_code=303)


@router.get("/switch-org/{org_id}")
async def switch_org(request: Request, org_id: str):
    from aios.api.deps import get_dashboard_user
    from aios.db.backend import db_session
    from aios.db.models import Organization, OrganizationMembership
    from sqlalchemy import select
    user = await get_dashboard_user(request)
    if not user:
        return RedirectResponse("/dashboard", status_code=303)
    # allow superadmin or pixordigital@gmail.com or any user with membership
    allowed = False
    if user.role == "superadmin" or (user.email or "").lower() == "pixordigital@gmail.com":
        allowed = True
    else:
        async with db_session() as db:
            row = (await db.execute(select(OrganizationMembership).where(
                OrganizationMembership.user_id == user.id,
                OrganizationMembership.org_id == org_id
            ))).scalars().first()
            if row:
                allowed = True
    if not allowed:
        # also check org exists for special email
        if (user.email or "").lower() == "pixordigital@gmail.com":
            async with db_session() as db:
                org = await db.get(Organization, org_id)
                if org and org.is_active:
                    allowed = True
    if not allowed:
        return RedirectResponse("/dashboard", status_code=303)
    resp = RedirectResponse("/dashboard", status_code=303)
    resp.set_cookie(
        key="aios_impersonate_org", value=org_id,
        max_age=86400 * 7, httponly=True, samesite="strict",
        secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https",
        path="/",
    )
    return resp


@router.get("/switch-org/clear")
async def clear_switch(request: Request):
    resp = RedirectResponse("/dashboard", status_code=303)
    resp.delete_cookie("aios_impersonate_org", path="/")
    return resp


# ═══ WhatsApp Template Studio (Meta Cloud API) ═══
#
# Templates are assets of a WhatsApp Business Account, not of this app. Every
# query below is scoped by org_id AND waba_id: there is deliberately no global
# "the" WABA, because a template created under one tenant's WABA does not exist
# under another's and reading it across would be both wrong and a data leak.

def _wa_meta_client(conn):
    from aios.config import settings
    from aios.core.meta_api import MetaWhatsAppClient
    return MetaWhatsAppClient.from_connection(
        conn, app_secret=getattr(settings, "whatsapp_app_secret", "") or ""
    )


async def _wa_get_connection(db, org_id: str):
    from aios.db.models import WhatsappConnection
    res = await db.execute(
        select(WhatsappConnection).where(WhatsappConnection.org_id == org_id)
        .order_by(WhatsappConnection.created_at.desc())
    )
    return (res.scalars().all() or [None])[0]


async def _wa_lint_for(tpl, db, org_id: str):
    """Run the deterministic linter with the org's own bodies for the duplicate check."""
    from aios.core.template_lint import TemplateDraft, lint_template
    from aios.db.models import WhatsappTemplate
    # Exclude the template being edited, otherwise a template is always a
    # duplicate of itself and can never pass its own lint.
    q = select(WhatsappTemplate.body).where(
        WhatsappTemplate.org_id == org_id,
        WhatsappTemplate.language == tpl.language,
    )
    if tpl.id:
        q = q.where(WhatsappTemplate.id != tpl.id)
    others = (await db.execute(q)).scalars().all()
    return lint_template(TemplateDraft(
        name=tpl.name, language=tpl.language, category=tpl.category,
        header_text=tpl.header_text or "", body=tpl.body or "", footer=tpl.footer or "",
        examples=dict(tpl.examples_json or {}), existing_bodies=[b for b in others if b],
    ))


@router.get("/whatsapp/templates", response_class=HTMLResponse)
async def wa_templates_page(request: Request, status: str = ""):
    """List this org's templates with Meta's full status set.

    PAUSED / DISABLED / LIMIT_EXCEEDED are not rejections: they mean a template
    that WAS approved stopped being sendable. Automations reference templates by
    name, so collapsing these into "rejected" would hide broken sends.
    """
    org_id = await _org_filter(request)
    from aios.db.models import WhatsappConnection, WhatsappTemplate
    async with db_session() as db:
        tpls = (await db.execute(
            select(WhatsappTemplate).where(WhatsappTemplate.org_id == org_id)
            .order_by(WhatsappTemplate.updated_at.desc())
        )).scalars().all()
        if status:
            tpls = [t for t in tpls if (t.status or "") == status.upper()]
        conns = (await db.execute(
            select(WhatsappConnection).where(WhatsappConnection.org_id == org_id)
        )).scalars().all()
        conn = conns[0] if conns else None
    counts: dict[str, int] = {}
    for t in tpls:
        counts[t.status] = counts.get(t.status, 0) + 1
    from aios.db.models import TEMPLATE_STATUSES
    return await _render(
        "whatsapp_templates.html", request, title="Templates WhatsApp",
        templates=tpls, connection=conn, connections=conns,
        status=status, counts=counts, all_statuses=TEMPLATE_STATUSES,
    )


@router.get("/whatsapp/templates/connect", response_class=HTMLResponse)
async def wa_templates_connect_page(request: Request):
    """Manual WABA onboarding: the tenant pastes their own system-user token.

    Deliberately not Embedded Signup — that would require registering as a Meta
    Tech Provider with Advanced access and an App Review that can be rejected.
    Per-tenant WABA + customer-generated token needs neither.
    """
    org_id = await _org_filter(request)
    async with db_session() as db:
        conn = await _wa_get_connection(db, org_id)
    return await _render(
        "whatsapp_template_connect.html", request, title="Conectar WABA",
        connection=conn,
    )


@router.post("/whatsapp/templates/connect")
async def wa_templates_connect_save(request: Request):
    org_id = await _org_filter(request)
    from aios.core.secrets import encrypt_secret
    from aios.db.models import WhatsappConnection
    form = await request.form()
    waba_id = fstr(form, "waba_id").strip()
    token = fstr(form, "access_token").strip()
    phone = fstr(form, "phone_number_id").strip()
    display = fstr(form, "display_name").strip()
    if not waba_id or not token:
        return RedirectResponse("/dashboard/whatsapp/templates/connect?error=missing", status_code=303)
    import secrets as _secrets
    async with db_session() as db:
        existing = await _wa_get_connection(db, org_id)
        # Encrypt the token. Never store it in a new plaintext column.
        enc = encrypt_secret(token)
        if existing and existing.waba_id == waba_id:
            existing.access_token_enc = enc
            if phone:
                existing.phone_number_id = phone
            if display:
                existing.display_name = display
            conn = existing
        else:
            conn = WhatsappConnection(
                org_id=org_id, waba_id=waba_id, phone_number_id=phone or None,
                display_name=display or waba_id, access_token_enc=enc, status="unverified",
            )
            db.add(conn)
        # Per-connection webhook secret so one tenant cannot flip another's
        # template state. The webhook fails closed when this is unset.
        if not conn.webhook_secret_enc:
            conn.webhook_secret_enc = encrypt_secret(_secrets.token_urlsafe(32))
        await db.commit()
    return RedirectResponse("/dashboard/whatsapp/templates/connect?saved=1", status_code=303)


@router.post("/whatsapp/templates/connect/verify")
async def wa_templates_connect_verify(request: Request):
    """Validate pasted credentials against Meta before trusting them."""
    from datetime import datetime, timezone
    org_id = await _org_filter(request)
    from aios.core.meta_api import MetaAPIError
    async with db_session() as db:
        conn = await _wa_get_connection(db, org_id)
        if not conn:
            return RedirectResponse("/dashboard/whatsapp/templates/connect?error=missing", status_code=303)
        try:
            info = await _wa_meta_client(conn).verify_connection()
            conn.status = "verified"
            conn.last_verified_at = datetime.now(timezone.utc).replace(tzinfo=None)
            conn.display_name = info.get("name") or conn.display_name
            await db.commit()
            return RedirectResponse("/dashboard/whatsapp/templates/connect?verified=1", status_code=303)
        except MetaAPIError as e:
            # Surface Meta's own code and message. Do not paraphrase.
            conn.status = "error"
            await db.commit()
            logger.error("WABA verify failed org=%s code=%s msg=%s", org_id, e.code, e.raw_message)
            return RedirectResponse(
                f"/dashboard/whatsapp/templates/connect?error=meta&code={e.code}", status_code=303
            )
        except Exception:
            logger.exception("WABA verify crashed org=%s", org_id)
            return RedirectResponse("/dashboard/whatsapp/templates/connect?error=crash", status_code=303)


@router.get("/whatsapp/templates/new", response_class=HTMLResponse)
async def wa_template_new(request: Request):
    org_id = await _org_filter(request)
    from aios.db.models import TEMPLATE_CATEGORIES
    async with db_session() as db:
        conn = await _wa_get_connection(db, org_id)
    if not conn:
        return RedirectResponse("/dashboard/whatsapp/templates/connect?need=1", status_code=303)
    return await _render(
        "whatsapp_template_edit.html", request, title="Novo template",
        tpl=None, connection=conn, findings=[], categories=TEMPLATE_CATEGORIES,
    )


@router.get("/whatsapp/templates/{tpl_id}/edit", response_class=HTMLResponse)
async def wa_template_edit(request: Request, tpl_id: str):
    org_id = await _org_filter(request)
    from aios.db.models import TEMPLATE_CATEGORIES, WhatsappTemplate
    async with db_session() as db:
        # org_id in the WHERE, not just a post-fetch check
        tpl = (await db.execute(
            select(WhatsappTemplate).where(
                WhatsappTemplate.id == tpl_id, WhatsappTemplate.org_id == org_id
            )
        )).scalar_one_or_none()
        if not tpl:
            return HTMLResponse("<h2>Template não encontrado</h2>", status_code=404)
        conn = await _wa_get_connection(db, org_id)
        findings = await _wa_lint_for(tpl, db, org_id)
    findings = [f.as_dict() for f in findings]
    editable = tpl.status in ("DRAFT", "REJECTED", "PAUSED", "APPROVED")
    quota_note = _wa_edit_quota_note(tpl)
    return await _render(
        "whatsapp_template_edit.html", request, title=f"Template {tpl.name}",
        tpl=tpl, connection=conn, findings=findings, categories=TEMPLATE_CATEGORIES,
        editable=editable, quota_note=quota_note,
    )


def _wa_edit_quota_note(tpl) -> str:
    """Meta's edit quotas, stated before the attempt is wasted.

    APPROVED templates: 1 edit per 24h, 10 per 30 days. REJECTED/PAUSED: unlimited.
    Editing an APPROVED template re-enters review.
    """
    if tpl.status == "APPROVED":
        return (f"Aprovado: Meta permite 1 edição a cada 24h e 10 em 30 dias. "
                f"Edições usadas (registradas aqui): {tpl.edit_count}. Editar reenvia para revisão.")
    if tpl.status in ("REJECTED", "PAUSED"):
        return "Rejeitado/Pausado: Meta permite edições ilimitadas. Cada edição reenvia para revisão."
    if tpl.status == "PENDING":
        return "Em revisão no Meta (pode levar até 24h). Editar agora reinicia a revisão."
    return "Rascunho local — ainda não enviado ao Meta."


@router.post("/whatsapp/templates/save")
async def wa_template_save(request: Request):
    """Save a local draft. Never contacts Meta."""
    org_id = await _org_filter(request)
    from aios.db.models import WhatsappTemplate
    form = await request.form()
    name = fstr(form, "name").strip()
    language = fstr(form, "language", "pt_BR").strip()
    category = fstr(form, "category", "UTILITY").strip().upper()
    tpl_id = fstr(form, "tpl_id").strip()
    try:
        examples = json.loads(fstr(form, "examples", "{}"))
    except (json.JSONDecodeError, TypeError):
        examples = {}
    if not isinstance(examples, dict):
        examples = {}
    async with db_session() as db:
        conn = await _wa_get_connection(db, org_id)
        if not conn:
            return RedirectResponse("/dashboard/whatsapp/templates/connect?need=1", status_code=303)
        if tpl_id:
            tpl = (await db.execute(
                select(WhatsappTemplate).where(
                    WhatsappTemplate.id == tpl_id, WhatsappTemplate.org_id == org_id
                )
            )).scalar_one_or_none()
            if not tpl:
                return HTMLResponse("<h2>Template não encontrado</h2>", status_code=404)
            tpl.name = name; tpl.language = language; tpl.category = category
            tpl.header_text = fstr(form, "header_text").strip()
            tpl.body = fstr(form, "body").strip()
            tpl.footer = fstr(form, "footer").strip()
            tpl.examples_json = examples
            tpl.edit_count = (tpl.edit_count or 0) + 1
        else:
            tpl = WhatsappTemplate(
                org_id=org_id, connection_id=conn.id, waba_id=conn.waba_id,
                name=name, language=language, category=category,
                header_text=fstr(form, "header_text").strip(),
                body=fstr(form, "body").strip(),
                footer=fstr(form, "footer").strip(),
                examples_json=examples, status="DRAFT",
            )
            db.add(tpl)
        await db.commit()
        new_id = tpl.id
    return RedirectResponse(f"/dashboard/whatsapp/templates/{new_id}/edit", status_code=303)


@router.post("/whatsapp/templates/lint")
async def wa_template_lint_ajax(request: Request):
    """Live lint for the editor. Pure computation, no DB writes, no Meta calls."""
    form = await request.form()
    org_id = await _org_filter(request)
    from aios.core.template_lint import TemplateDraft, can_submit, lint_template, summarise
    try:
        examples = json.loads(fstr(form, "examples", "{}"))
    except (json.JSONDecodeError, TypeError):
        examples = {}
    if not isinstance(examples, dict):
        examples = {}
    tpl_id = fstr(form, "tpl_id").strip()
    existing = []
    if org_id:
        async with db_session() as db:
            from aios.db.models import WhatsappTemplate
            q = select(WhatsappTemplate.body).where(WhatsappTemplate.org_id == org_id)
            if tpl_id:
                q = q.where(WhatsappTemplate.id != tpl_id)
            existing = [b for b in (await db.execute(q)).scalars().all() if b]
    findings = lint_template(TemplateDraft(
        name=fstr(form, "name").strip(),
        language=fstr(form, "language", "pt_BR").strip(),
        category=fstr(form, "category", "UTILITY").strip().upper(),
        header_text=fstr(form, "header_text").strip(),
        body=fstr(form, "body").strip(),
        footer=fstr(form, "footer").strip(),
        examples=examples, existing_bodies=existing,
    ))
    return JSONResponse({
        "findings": [f.as_dict() for f in findings],
        "can_submit": can_submit(findings),
        "summary": summarise(findings),
    })


@router.post("/whatsapp/templates/{tpl_id}/submit")
async def wa_template_submit(request: Request, tpl_id: str):
    """Human-only submission to Meta.

    There is deliberately no agent-facing submit tool. Submitting consumes WABA
    review quota and rejections degrade the tenant's quality rating, so it stays
    behind an explicit click.
    """
    org_id = await _org_filter(request)
    from aios.api.deps import get_dashboard_user
    from aios.core.meta_api import MetaAPIError, TemplateComponents
    from aios.core.template_lint import errors
    from aios.db.models import AuditLog, WhatsappTemplate
    from datetime import datetime, timezone

    async with db_session() as db:
        tpl = (await db.execute(
            select(WhatsappTemplate).where(
                WhatsappTemplate.id == tpl_id, WhatsappTemplate.org_id == org_id
            )
        )).scalar_one_or_none()
        if not tpl:
            return HTMLResponse("<h2>Template não encontrado</h2>", status_code=404)
        findings = await _wa_lint_for(tpl, db, org_id)
        blocking = errors(findings)
        if blocking:
            return RedirectResponse(
                f"/dashboard/whatsapp/templates/{tpl_id}/edit?error=lint", status_code=303
            )
        conn = await _wa_get_connection(db, org_id)
        if not conn:
            return RedirectResponse("/dashboard/whatsapp/templates/connect?need=1", status_code=303)
        comps = TemplateComponents(
            header_text=tpl.header_text or "", body=tpl.body or "",
            footer=tpl.footer or "", examples=dict(tpl.examples_json or {}),
        )
        client = _wa_meta_client(conn)
        u = await get_dashboard_user(request)
        try:
            if tpl.meta_template_id:
                res = await client.edit_template(tpl.meta_template_id, category=tpl.category, components=comps)
            else:
                res = await client.create_template(
                    name=tpl.name, language=tpl.language, category=tpl.category, components=comps
                )
            tpl.meta_template_id = str(res.get("id") or tpl.meta_template_id or "")
            # Meta returns PENDING; review takes up to 24h. Do not claim APPROVED.
            tpl.status = (res.get("status") or "PENDING").upper()
            tpl.rejected_reason = None
            tpl.submitted_at = datetime.now(timezone.utc).replace(tzinfo=None)
            tpl.submitted_by = u.id if u else None
            db.add(AuditLog(
                org_id=org_id, user_id=u.id if u else None,
                action="whatsapp_template_submit", resource_type="whatsapp_template",
                resource_id=tpl.id,
                details={"name": tpl.name, "language": tpl.language, "status": tpl.status},
            ))
            await db.commit()
        except MetaAPIError as e:
            await db.rollback()
            # Record the failure so the operator can see Meta's real reason.
            db.add(AuditLog(
                org_id=org_id, action="whatsapp_template_submit_failed",
                resource_type="whatsapp_template", resource_id=tpl.id,
                details={"code": e.code, "message": e.raw_message},
            ))
            await db.commit()
            logger.error("template submit failed org=%s tpl=%s code=%s", org_id, tpl_id, e.code)
            return RedirectResponse(
                f"/dashboard/whatsapp/templates/{tpl_id}/edit?error=meta&code={e.code}", status_code=303
            )
    return RedirectResponse(f"/dashboard/whatsapp/templates/{tpl_id}/edit?submitted=1", status_code=303)


@router.post("/whatsapp/templates/{tpl_id}/sync")
async def wa_template_sync(request: Request, tpl_id: str):
    """Pull this template's current status from Meta on demand."""
    org_id = await _org_filter(request)
    from datetime import datetime, timezone
    from aios.core.meta_api import MetaAPIError
    from aios.db.models import WhatsappTemplate
    async with db_session() as db:
        tpl = (await db.execute(
            select(WhatsappTemplate).where(
                WhatsappTemplate.id == tpl_id, WhatsappTemplate.org_id == org_id
            )
        )).scalar_one_or_none()
        if not tpl:
            return HTMLResponse("<h2>Template não encontrado</h2>", status_code=404)
        conn = await _wa_get_connection(db, org_id)
        if not conn or not tpl.meta_template_id:
            return RedirectResponse(f"/dashboard/whatsapp/templates/{tpl_id}/edit", status_code=303)
        try:
            info = await _wa_meta_client(conn).get_template(tpl.meta_template_id)
            _wa_apply_meta_state(tpl, info)
            tpl.last_synced_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await db.commit()
        except MetaAPIError as e:
            await db.rollback()
            logger.error("template sync failed org=%s code=%s", org_id, e.code)
            return RedirectResponse(
                f"/dashboard/whatsapp/templates/{tpl_id}/edit?error=meta&code={e.code}", status_code=303
            )
    return RedirectResponse(f"/dashboard/whatsapp/templates/{tpl_id}/edit?synced=1", status_code=303)


def _wa_apply_meta_state(tpl, info: dict) -> None:
    """Copy Meta's state onto our row. Never invent a rejection reason.

    Meta's rejected_reason is a closed enum and NONE is a valid value; when it
    is absent we leave rejection_note explaining that, rather than guessing.
    """
    st = (info.get("status") or "").upper()
    if st:
        tpl.status = st
    reason = info.get("rejected_reason")
    tpl.rejected_reason = reason or None
    if reason and reason not in ("NONE", ""):
        tpl.rejection_note = f"Meta informou: {reason}"
    elif st == "REJECTED":
        tpl.rejection_note = (
            "Meta rejeitou sem informar um motivo específico (rejected_reason = NONE). "
            "Motivos como duplicidade não aparecem nesse campo — confira se o corpo é "
            "idêntico a um template já aprovado."
        )
    else:
        tpl.rejection_note = ""
    qs = (info.get("quality_score") or {})
    if isinstance(qs, dict):
        tpl.quality_score = qs.get("score")
    elif isinstance(qs, str):
        tpl.quality_score = qs


@router.get("/whatsapp/templates/{tpl_id}", response_class=HTMLResponse)
async def wa_template_detail(request: Request, tpl_id: str):
    return RedirectResponse(f"/dashboard/whatsapp/templates/{tpl_id}/edit", status_code=303)


# ─── Simple Mode Routes (Camada de Abstração Não-Técnica) ───

from aios.core.simple_compiler import PLUG_AND_PLAY_SOLUTIONS, compile_plug_and_play_agent


@router.get("/simple/wizard", response_class=HTMLResponse)
async def simple_wizard_page(request: Request):
    """Wizard plug-and-play de 1 minuto para criação de atendentes."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        wa_ch = (await db.execute(
            select(ChannelConnection).where(
                ChannelConnection.org_id == org_id,
                ChannelConnection.channel_type.in_(["evolution", "whatsapp"]),
                ChannelConnection.is_active == True,
            )
        )).scalars().first()
    return await _render(
        "simple_assistant_wizard.html",
        request,
        title="Criar Atendente em 1 Minuto",
        solutions=PLUG_AND_PLAY_SOLUTIONS,
        wa_connected=wa_ch is not None,
    )


@router.post("/simple/create")
async def simple_create_agent(
    request: Request,
    solution_key: str = Form("whatsapp_atendente"),
    name: str = Form(""),
    business_name: str = Form(""),
    business_description: str = Form(""),
    intelligence_level: str = Form("fast"),
    tone: str = Form("amigavel"),
    business_hours: str = Form("Segunda a Sexta, das 08h às 18h"),
    off_hours_behavior: str = Form("take_note"),
    rules: list[str] = Form(default=[]),
):
    org_id = await _org_filter(request)
    compiled = compile_plug_and_play_agent(
        solution_key=solution_key,
        name=name,
        business_name=business_name,
        business_description=business_description,
        intelligence_level=intelligence_level,
        tone=tone,
        rules=rules,
        business_hours=business_hours,
        off_hours_behavior=off_hours_behavior,
    )

    async with db_session() as db:
        if await _agent_name_taken(db, org_id, compiled["name"]):
            return RedirectResponse(
                f"/dashboard/simple/assistants?deploy=failed&reason={quote('Já existe um agente com este nome nesta organização')}",
                status_code=303,
            )
        agent = Agent(
            org_id=org_id,
            name=compiled["name"],
            agent_type=compiled["agent_type"],
            system_prompt=compiled["system_prompt"],
            llm_config=compiled["llm_config"],
            tools=compiled["tools"],
            memory_config=compiled["memory_config"],
            governance_config=compiled["governance_config"],
            extra_data=compiled["extra_data"],
            status="draft",
        )
        db.add(agent)
        await db.commit()

        # Vincula ao canal WhatsApp existente se houver um sem agente
        wa_ch = (await db.execute(
            select(ChannelConnection).where(
                ChannelConnection.org_id == org_id,
                ChannelConnection.channel_type.in_(["evolution", "whatsapp"]),
            )
        )).scalars().first()
        if wa_ch and not wa_ch.agent_id:
            wa_ch.agent_id = agent.id
            await db.commit()

        # Ativa somente depois de o provedor responder; sem prova, fica draft.
        from aios.core.deployment import DeploymentError, deploy_and_verify
        user_id = getattr(request.state, "user_id", None)
        try:
            await deploy_and_verify(db, agent, org_id, user_id=user_id)
        except DeploymentError as exc:
            return RedirectResponse(
                f"/dashboard/simple/assistants?deploy=failed&reason={quote(str(exc))}",
                status_code=303,
            )

    return RedirectResponse("/dashboard/simple/assistants?deploy=ok", status_code=303)


@router.get("/calendar", response_class=HTMLResponse)
async def calendar_page(request: Request):
    """Agenda nativa — semana/dia/agenda."""
    await _org_filter(request)
    user_id = getattr(request.state, "user_id", "") or ""
    return await _render(
        "calendar.html",
        request,
        title="Agenda",
        owner_user_id=str(user_id),
    )


@router.get("/meet", response_class=HTMLResponse)
async def meet_dash_landing(request: Request):
    """AIOS Meet dentro do shell do dashboard (membros). Guests: /meet/{room} público."""
    return await _render(
        "meet_dash.html", request, title="Meet",
        room="", event_id="",
    )


@router.get("/meet/{room}", response_class=HTMLResponse)
async def meet_dash_room(request: Request, room: str):
    return await _render(
        "meet_dash.html", request, title="Meet",
        room=room, event_id=request.query_params.get("event", ""),
    )


@router.get("/coach", response_class=HTMLResponse)
async def coach_page(request: Request):
    """Sales Coach — análise de calls + simulação de objeções."""
    return await _render("coach.html", request, title="Coach de Vendas")


# ─── Assistente pessoal (bubble) ───
# Conversation has no user_id/title/channel_type columns (channel +
# external_id instead, aios/db/models.py:192ff); the owner lives in
# extra_data.owner_user_id and external_id anchors one thread per user.

async def _find_assistant_agent(db, org_id: str):
    typed = (await db.execute(
        select(Agent)
        .where(Agent.org_id == org_id, Agent.agent_type == "personal_assistant", Agent.status == "active")
        .order_by(Agent.created_at.asc())
    )).scalars().first()
    if typed is not None:
        return typed
    # Dashboard saves can coerce agent_type to "custom" (form type list);
    # fall back to the template flags stamped in extra_data by apply_template.
    actives = (await db.execute(
        select(Agent)
        .where(Agent.org_id == org_id, Agent.status == "active")
        .order_by(Agent.created_at.asc())
    )).scalars().all()
    for a in actives:
        extra = a.extra_data or {}
        if extra.get("owner_only") and extra.get("pixor_only"):
            return a
    return None


async def _assistant_conversation(db, org_id: str, user_id: str, create: bool = False):
    """Per-user bubble thread for the org's personal_assistant agent (or None)."""
    agent = await _find_assistant_agent(db, org_id)
    if agent is None:
        return None
    convs = (await db.execute(
        select(Conversation)
        .where(Conversation.org_id == org_id, Conversation.agent_id == agent.id)
        .order_by(Conversation.created_at.asc())
        .limit(20)
    )).scalars().all()
    for conv in convs:
        extra = conv.extra_data or {}
        if extra.get("source") == "assistant_bubble" and str(extra.get("owner_user_id") or "") == str(user_id):
            return conv
    if not create:
        return None
    conv = Conversation(
        org_id=org_id,
        agent_id=agent.id,
        channel="dashboard",
        external_id=f"user:{user_id}",
        extra_data={"source": "assistant_bubble", "owner_user_id": str(user_id)},
    )
    db.add(conv)
    await db.flush()
    return conv


@router.get("/assistant/status")
async def assistant_status(request: Request):
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        return JSONResponse({"enabled": False, "has_agent": False, "error": "unauthenticated"}, status_code=401)
    org_id = await _org_filter(request)
    enabled = await _voice_allowed(org_id)
    has_agent = False
    if enabled:
        async with db_session() as db:
            has_agent = await _find_assistant_agent(db, org_id) is not None
    return JSONResponse({"enabled": enabled, "has_agent": has_agent})


@router.post("/assistant/message")
async def assistant_message(request: Request):
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)
    org_id = await _org_filter(request)
    if not await _voice_allowed(org_id):
        return JSONResponse({"enabled": False, "error": "Assistente não disponível"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    content = str((body or {}).get("content") or "").strip()
    if not content:
        return JSONResponse({"error": "content required"}, status_code=400)
    async with db_session() as db:
        conv = await _assistant_conversation(db, org_id, str(user_id), create=True)
        if conv is None:
            return JSONResponse({"enabled": False, "error": "Assistente não criado ainda"}, status_code=404)
        msg = Message(conversation_id=conv.id, role="user", content=content, org_id=org_id)
        db.add(msg)
        await db.commit()
        await db.refresh(msg)

        from aios.core.limits import check_org_limits

        allowed, reason = await check_org_limits(org_id, db, user_id=str(user_id))
        if not allowed:
            reply = Message(conversation_id=conv.id, role="assistant", content=f"⚠️ {reason}", org_id=org_id)
            db.add(reply)
            await db.commit()
            await db.refresh(reply)
            return JSONResponse({
                "ok": True, "user_message_id": msg.id, "conversation_id": conv.id,
                "reply_message_id": reply.id,
            })

        from aios.core.dead_letter import write_dlq
        from aios.tasks.queue import enqueue_task

        turn = {
            "message_id": msg.id,
            "conversation_id": conv.id,
            "text": content,
            "org_id": org_id,
            "user_id": str(user_id),
        }
        job = await enqueue_task(
            "aios.tasks.jobs.conversation_turn_job", turn, _job_id=f"conv-turn:{msg.id}",
        )
        if job is None:
            await write_dlq(
                direction="outbound",
                channel_type="dashboard",
                job_name="aios.tasks.jobs.conversation_turn_job",
                payload={"args": [turn], "kwargs": {}},
                error="enqueue failed: redis unavailable",
                org_id=org_id,
                conversation_id=conv.id,
            )
        return JSONResponse({"ok": True, "user_message_id": msg.id, "conversation_id": conv.id})


@router.get("/assistant/messages")
async def assistant_messages(request: Request, after_ts: str | None = None, limit: int = 50):
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        return JSONResponse({"error": "unauthenticated", "messages": []}, status_code=401)
    org_id = await _org_filter(request)
    if not await _voice_allowed(org_id):
        return JSONResponse({"enabled": False, "messages": []})
    async with db_session() as db:
        conv = await _assistant_conversation(db, org_id, str(user_id), create=False)
        if conv is None:
            return JSONResponse({"messages": []})
        q = (
            select(Message)
            .where(Message.conversation_id == conv.id, Message.role != "system")
            .order_by(Message.created_at.asc())
            .limit(max(1, min(int(limit or 50), 200)))
        )
        if after_ts:
            try:
                ts = datetime.fromisoformat(after_ts.replace("Z", "+00:00"))
                if ts.tzinfo is not None:
                    ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
                q = q.where(Message.created_at > ts)
            except ValueError:
                pass
        rows = (await db.execute(q)).scalars().all()
        return JSONResponse({"messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in rows
        ]})


@router.get("/simple/assistants", response_class=HTMLResponse)
async def simple_assistants_page(request: Request):
    """Lista visual dos atendentes em cards descomplicados."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        agents = (await db.execute(
            select(Agent).where(Agent.org_id == org_id).order_by(Agent.created_at.desc())
        )).scalars().all()
    return await _render(
        "simple_assistants.html",
        request,
        title="Meus Atendentes",
        assistants=agents,
    )


@router.post("/simple/assistants/{agent_id}/toggle")
async def simple_toggle_assistant(request: Request, agent_id: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        ag = (await db.execute(
            select(Agent).where(Agent.id == agent_id, Agent.org_id == org_id)
        )).scalars().first()
        if ag and ag.status in ("active", "paused"):
            ag.status = "paused" if ag.status == "active" else "active"
            await db.commit()
    referer = request.headers.get("referer") or "/dashboard/simple/assistants"
    return RedirectResponse(referer, status_code=303)


@router.get("/simple/inbox", response_class=HTMLResponse)
async def simple_inbox_page(request: Request, conv_id: str | None = None):
    """Inbox estilo WhatsApp Web limpo com transbordo humano de 1 clique."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        convs = (await db.execute(
            select(Conversation).where(Conversation.org_id == org_id).order_by(Conversation.created_at.desc()).limit(100)
        )).scalars().all()
        await _decorate_conversation_rows(db, convs)

        selected_conv = None
        messages = []
        target_id = conv_id or (convs[0].id if convs else None)
        if target_id:
            selected_conv = (await db.execute(
                select(Conversation).where(Conversation.id == target_id, Conversation.org_id == org_id)
            )).scalars().first()
            if selected_conv:
                messages = (await db.execute(
                    select(Message).where(Message.conversation_id == selected_conv.id).order_by(Message.created_at.asc())
                )).scalars().all()

    return await _render(
        "simple_inbox.html",
        request,
        title="Atendimento & Conversas",
        conversations=convs,
        selected_conv=selected_conv,
        messages=messages,
    )


async def _decorate_conversation_rows(db, conversations: list[Conversation]) -> None:
    """Attach batched identity, latest-message, and count fields for inbox rows."""
    if not conversations:
        return
    conv_ids = [conv.id for conv in conversations]
    count_rows = (await db.execute(
        select(Message.conversation_id, func.count(Message.id))
        .where(Message.conversation_id.in_(conv_ids))
        .group_by(Message.conversation_id)
    )).all()
    counts = {conversation_id: count for conversation_id, count in count_rows}

    ranked_messages = select(
        Message.conversation_id.label("conversation_id"),
        Message.content.label("content"),
        Message.created_at.label("created_at"),
        func.row_number().over(
            partition_by=Message.conversation_id,
            order_by=(Message.created_at.desc(), Message.id.desc()),
        ).label("row_number"),
    ).where(Message.conversation_id.in_(conv_ids)).subquery()
    latest_rows = (await db.execute(
        select(ranked_messages.c.conversation_id, ranked_messages.c.content, ranked_messages.c.created_at)
        .where(ranked_messages.c.row_number == 1)
    )).all()
    latest = {conversation_id: (content, created_at) for conversation_id, content, created_at in latest_rows}

    for conv in conversations:
        extra = conv.extra_data or {}
        conv._msg_count = counts.get(conv.id, 0)
        conv._contact_label = extra.get("contact_name") or extra.get("from_number") or conv.external_id or "Contato sem identificação"
        conv._last_message, conv._last_message_at = latest.get(conv.id, ("", conv.updated_at))


@router.post("/simple/inbox/{conv_id}/handover")
async def simple_handover_action(request: Request, conv_id: str, action: str = Form(...)):
    """Transbordo imediato: 'take' (humano assume) ou 'release' (devolve para o robô)."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        conv = (await db.execute(
            select(Conversation).where(Conversation.id == conv_id, Conversation.org_id == org_id)
        )).scalars().first()
        if conv:
            ed = dict(conv.extra_data or {})
            hd = dict(ed.get("handover", {}))
            hd["status"] = "human" if action == "take" else "bot"
            ed["handover"] = hd
            conv.extra_data = ed
            await db.commit()
    return RedirectResponse(f"/dashboard/simple/inbox?conv_id={conv_id}", status_code=303)


@router.post("/conversations/{conv_id}/message")
async def simple_inbox_send(request: Request, conv_id: str, content: str = Form(...)):
    """Human reply from the simple inbox. Persists as attendant message and
    returns to the thread (WhatsApp delivery via channel send is not wired
    here — same gap as the API dashboard-chat send)."""
    org_id = await _org_filter(request)
    text = (content or "").strip()
    if text:
        async with db_session() as db:
            conv = (await db.execute(
                select(Conversation).where(Conversation.id == conv_id, Conversation.org_id == org_id)
            )).scalars().first()
            if conv:
                db.add(Message(conversation_id=conv.id, org_id=org_id, role="assistant", content=text))
                await db.commit()
    return RedirectResponse(f"/dashboard/simple/inbox?conv_id={conv_id}", status_code=303)


@router.get("/simple/knowledge", response_class=HTMLResponse)
async def simple_knowledge_page(request: Request):
    """Página de base de conhecimento descomplicada para o gestor."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.core.storage import list_artifacts

        docs = await list_artifacts(db, org_id)

        org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalars().first()
        org_faqs = (org.extra_data or {}).get("faqs", []) if org else []

    return await _render(
        "simple_knowledge.html",
        request,
        title="Treinar Atendentes",
        files=docs,
        faqs=org_faqs,
    )


@router.post("/simple/knowledge/faq")
async def simple_add_faq(request: Request, question: str = Form(...), answer: str = Form(...)):
    org_id = await _org_filter(request)
    async with db_session() as db:
        org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalars().first()
        if org:
            ed = dict(org.extra_data or {})
            faqs = list(ed.get("faqs", []))
            faqs.append({"question": question.strip(), "answer": answer.strip()})
            ed["faqs"] = faqs
            org.extra_data = ed
            await db.commit()
    return RedirectResponse("/dashboard/simple/knowledge", status_code=303)


@router.post("/simple/knowledge/upload")
async def simple_knowledge_upload(request: Request):
    """Envia arquivo de conhecimento reutilizando o pipeline real de artefatos."""
    from aios.core.file_validation import validate_file
    from aios.core.storage import save_artifact

    org_id = await _org_filter(request)
    form = await request.form()
    file_field = ffile(form, "file")
    if not file_field:
        return RedirectResponse("/dashboard/simple/knowledge", status_code=303)
    content = await file_field.read()
    valid, content_type = validate_file(file_field.filename or "file", bytes(content))
    if not valid:
        return HTMLResponse(
            f"<h2>Arquivo inválido</h2><p>{content_type}</p><a href='/dashboard/simple/knowledge'>Voltar</a>",
            status_code=400,
        )
    async with db_session() as db:
        await save_artifact(
            db=db,
            org_id=org_id,
            filename=file_field.filename or "file",
            content=bytes(content),
            content_type=content_type,
        )
    return RedirectResponse("/dashboard/simple/knowledge", status_code=303)


@router.post("/simple/knowledge/{art_id}/delete")
async def simple_knowledge_delete(request: Request, art_id: str):
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.db.models import Artifact
        art = await db.get(Artifact, art_id)
        if art and art.org_id == org_id:
            await db.delete(art)
            await db.commit()
    return RedirectResponse("/dashboard/simple/knowledge", status_code=303)





# ─── ARVO absorbed revenue control plane pages ───

@router.get("/arvo/control-center", response_class=HTMLResponse)
async def arvo_control_center(request: Request):
    """ARVO Revenue / financial Control Center absorbed into AIOS (single app)."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.governance.arvo.financial import sum_amounts
        from aios.governance.arvo.models import FinancialLedger, Finding

        findings = (await db.execute(
            select(Finding).where(Finding.org_id == org_id).order_by(Finding.severity.desc())
        )).scalars().all()
        exposure = sum_amounts([f.exposure_amount for f in findings])
        verified_amounts = (await db.execute(
            select(FinancialLedger.amount).where(FinancialLedger.org_id == org_id, FinancialLedger.entry_type == "VERIFIED")
        )).scalars().all()
        verified = sum_amounts(list(verified_amounts))
    return await _render("arvo/control_center.html", request, title="ARVO — Revenue", findings=findings, exposure=exposure, verified=verified)


def _arvo_trace_id(*sources: dict | None) -> str | None:
    """Read stored AIOS business_trace_id from provenance / evidence_pack dicts."""
    for src in sources:
        if not isinstance(src, dict):
            continue
        trace = src.get("business_trace_id")
        if not trace:
            nested = src.get("payload")
            if isinstance(nested, dict):
                trace = nested.get("business_trace_id")
        if trace:
            return str(trace)
    return None


@router.get("/arvo/findings", response_class=HTMLResponse)
async def arvo_findings(request: Request):
    """ARVO findings list (absorbed from ARVO /findings)."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.governance.arvo.models import Finding
        rows = (await db.execute(
            select(Finding).where(Finding.org_id == org_id).order_by(Finding.created_at.desc())
        )).scalars().all()
    findings = [
        {
            "id": r.id,
            "title": r.title,
            "kind": r.kind,
            "status": r.status,
            "severity": r.severity,
            "exposure": r.exposure_amount,
            "currency": r.currency,
            "trace": _arvo_trace_id(r.provenance, r.evidence_pack),
        }
        for r in rows
    ]
    return await _render("arvo/findings.html", request, title="Findings", findings=findings)


@router.get("/arvo/evidence", response_class=HTMLResponse)
async def arvo_evidence(request: Request, limit: int = 20, offset: int = 0):
    """ARVO evidence packs (absorbed from ARVO /evidence)."""
    org_id = await _org_filter(request)
    try:
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
    except (TypeError, ValueError):
        limit, offset = 20, 0
    async with db_session() as db:
        from aios.governance.arvo.models import Finding, FindingEvidence
        rows = (await db.execute(
            select(Finding).where(Finding.org_id == org_id)
        )).scalars().all()
        evs = (await db.execute(
            select(FindingEvidence)
            .join(Finding, FindingEvidence.finding_id == Finding.id)
            .where(Finding.org_id == org_id)
        )).scalars().all()
    ev_by_finding: dict[str, list] = {}
    for e in evs:
        ev_by_finding.setdefault(e.finding_id, []).append(e)
    scoped = [r for r in rows if r.evidence_pack or r.id in ev_by_finding]
    total = len(scoped)
    packs = scoped[offset:offset + limit]
    page_evs = evs[offset:offset + limit]
    packs_data = [
        {
            "id": r.id,
            "title": r.title,
            "kind": r.kind,
            "status": r.status,
            "exposure_amount": r.exposure_amount,
            "pack": r.evidence_pack,
            "provenance": r.provenance,
            "trace": _arvo_trace_id(r.provenance, r.evidence_pack),
        }
        for r in packs
    ]
    evs_data = [
        {
            "id": e.id,
            "finding_id": e.finding_id,
            "kind": e.kind,
            "content": e.content,
            "trace": _arvo_trace_id(e.content),
        }
        for e in page_evs
    ]
    return await _render(
        "arvo/evidence.html",
        request,
        title="Evidence",
        packs=packs_data,
        evidences=evs_data,
        limit=limit,
        offset=offset,
        total=total,
        prev_offset=max(offset - limit, 0),
        next_offset=offset + limit,
        has_next=offset + limit < total,
    )


@router.get("/arvo/financial-impact", response_class=HTMLResponse)
async def arvo_financial_impact(request: Request):
    """ARVO financial impact (absorbed from ARVO /financial-impact)."""
    org_id = await _org_filter(request)
    async with db_session() as db:
        from aios.governance.arvo.models import Finding, FinancialLedger
        from aios.governance.arvo.financial import D, sum_amounts
        findings = (await db.execute(
            select(Finding).where(Finding.org_id == org_id)
        )).scalars().all()
        ledger = (await db.execute(
            select(FinancialLedger).where(FinancialLedger.org_id == org_id)
        )).scalars().all()
    exposure = sum_amounts([f.exposure_amount for f in findings])
    debit = sum_amounts([row.amount for row in ledger if row.entry_type == "DEBIT"])
    credit = sum_amounts([row.amount for row in ledger if row.entry_type == "CREDIT"])
    verified = sum_amounts([row.amount for row in ledger if row.entry_type == "VERIFIED"])
    ex_f = D(exposure)
    ver_f = D(verified)
    leak_pct = int(ver_f / ex_f * 100) if ex_f > 0 else 0
    impact = {
        "debit": debit,
        "verified": verified,
        "credit": credit,
        "exposure": exposure,
        "findings": len(findings),
        "ledger_count": len(ledger),
        "leak_pct_verified": leak_pct,
    }
    return await _render("arvo/financial_impact.html", request, title="Financial Impact", impact=impact)
