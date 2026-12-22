import logging
import uuid
from typing import Any, cast
import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from aios.db.backend import get_db_backend, DatabaseBackend
from aios.db.models import Workflow, WorkflowRun, Credential, CredentialEvent
from aios.core.secrets import encrypt_secret
from aios.governance.security import record_security_event
from .deps import get_current_user, get_org_id, verify_org_access_async

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/automations", tags=["automations"])

_WEBHOOK_SIGNATURE_HEADERS = (
    "x-hub-signature-256",
    "x-slack-signature",
    "x-twilio-signature",
    "x-mailgun-signature",
)
_SENSITIVE_WEBHOOK_HEADERS = {"authorization", "cookie", *_WEBHOOK_SIGNATURE_HEADERS}


def _webhook_header_anomalies(headers: Any) -> list[str]:
    anomalies: list[str] = []
    for name in _WEBHOOK_SIGNATURE_HEADERS:
        val = headers.get(name)
        if val is None:
            continue
        sval = str(val).strip()
        if not sval:
            anomalies.append(f"{name}:empty")
        elif len(sval) > 512:
            anomalies.append(f"{name}:oversized")
    ct = str(headers.get("content-type") or "").strip().lower()
    if headers.get("content-length") in ("", "0") and ct.startswith("application/json"):
        # body may still arrive; only flag obvious empty+json mismatch when no body handled later
        pass
    return anomalies


async def _record_webhook_security_event(
    *,
    org_id: str | None,
    workflow_id: str | None,
    trigger_id: str | None,
    reason: str,
    severity: str = "medium",
    payload: dict[str, Any] | None = None,
) -> None:
    if not org_id:
        return
    data = {
        "reason": reason,
        "workflow_id": str(workflow_id) if workflow_id else None,
        "trigger_id": str(trigger_id) if trigger_id else None,
        **(payload or {}),
    }
    try:
        from aios.db.engine import async_session

        async with async_session() as sec_sess:
            await record_security_event(
                sec_sess,
                org_id=str(org_id),
                source="api.automations.webhook_dispatch",
                event_type="security.webhook.anomaly",
                severity=severity,
                actor_type="system",
                payload=data,
            )
            await sec_sess.commit()
    except Exception:
        logger.debug("webhook security event skipped", exc_info=True)

# Heterogeneous template config (names, descriptions, node lists, triggers).
# Annotated once here so every consumer sees dicts instead of mypy inferring
# Collection[str] from the first entry and flagging every .get below.
AUTOMATION_TEMPLATES: dict[str, dict[str, object]] = {
    "webhook_to_slack": {
        "name": "Webhook → Slack",
        "description": "Recebe webhook e notifica no Slack",
        "icon": "💬",
        "trigger": {"type": "webhook", "name": "Entrada webhook"},
        "nodes": [
            {"label": "Notificar Slack", "tool_name": "http_request", "tool_args": {"url": "{{json.slack_webhook_url}}", "method": "POST", "body": {"text": "Novo evento: {{json.body}}"}}, "output_key": "slack"},
        ],
    },
    "cron_report": {
        "name": "Agendamento → Relatório",
        "description": "Todo dia coleta dados e envia e-mail",
        "icon": "⏰",
        "trigger": {"type": "cron", "cron": "0 9 * * *", "name": "Diário 9h"},
        "nodes": [
            {"label": "Buscar dados", "tool_name": "http_request", "tool_args": {"url": "{{json.data_url}}", "method": "GET"}, "output_key": "data"},
            {"label": "Gerar resumo", "tool_name": "code", "tool_args": {"code": "output = {'resumo': f\"Registros: {len(input_data.get('json', [])) if isinstance(input_data.get('json'), list) else 1}\"}"}, "depends_on": ["__prev__"], "output_key": "resumo"},
        ],
    },
    "lead_to_crm": {
        "name": "Lead → CRM",
        "description": "Webhook de lead cria deal no CRM",
        "icon": "🎯",
        "trigger": {"type": "webhook", "name": "Novo lead"},
        "nodes": [
            {"label": "Criar deal", "tool_name": "http_request", "tool_args": {"url": "{{json.crm_url}}", "method": "POST", "body": {"name": "{{json.json.name}}", "email": "{{json.json.email}}"}}, "output_key": "crm"},
        ],
    },
    "enrich_and_notify": {
        "name": "Enriquecer + Notificar",
        "description": "Busca API, transforma e chama agente IA",
        "icon": "🤖",
        "trigger": {"type": "webhook", "name": "Enriquecer"},
        "nodes": [
            {"label": "Enriquecer", "tool_name": "http_request", "tool_args": {"url": "{{json.enrich_url}}?email={{json.json.email}}", "method": "GET"}, "output_key": "enrich"},
            {"label": "Formatar", "tool_name": "transform", "tool_args": {"input": {"raw": "{{outputs.enrich}}"}, "mapping": {"mensagem": "Lead {{json.json.name}} enriquecido"}}, "depends_on": ["__prev__"], "output_key": "msg"},
        ],
    },
    "poll_and_branch": {
        "name": "Condicional",
        "description": "Roteia fluxo por condição (idade, valor, status)",
        "icon": "🔀",
        "trigger": {"type": "webhook", "name": "Evento condicional"},
        "nodes": [
            {"label": "Verificar condição", "tool_name": "if_branch", "tool_args": {"condition": "input.get('valor',0) > 100", "input": {"valor": "{{json.json.valor}}"}}, "output_key": "check"},
            {"label": "Ação premium", "tool_name": "http_request", "tool_args": {"url": "{{json.premium_url}}", "method": "POST", "body": {"msg": "premium"}}, "depends_on": ["__prev__"], "condition": "outputs['check'] and 'true' in outputs['check']", "output_key": "premium"},
        ],
    },
    "delayed_action": {
        "name": "Atraso + Ação",
        "description": "Espera N segundos e executa próxima etapa",
        "icon": "⏳",
        "trigger": {"type": "webhook", "name": "Com atraso"},
        "nodes": [
            {"label": "Aguardar 10s", "tool_name": "wait", "tool_args": {"seconds": 10}, "output_key": "wait"},
            {"label": "Executar", "tool_name": "http_request", "tool_args": {"url": "{{json.done_url}}", "method": "POST", "body": {"done": True}}, "depends_on": ["__prev__"], "output_key": "done"},
        ],
    },
    "clinica": {"name": "Clínica — Confirmação consulta", "description": "Webhook agenda → WhatsApp confirmação + lembrete D-1 (case 30% menos falta)", "icon": "🏥", "trigger": {"type": "webhook", "name": "Nova consulta"}, "nodes": [{"label": "Confirmar WhatsApp", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendText/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{json.json.phone}}", "textMessage": {"text": "Olá {{json.json.name}}! Confirmamos sua consulta amanhã às {{json.json.hora}}. Responda SIM para confirmar."}}}, "output_key": "conf"}]},
    "imobiliaria": {"name": "Imobiliária — Lead qualificado", "description": "Lead portal → qualifica BANT → agenda visita (case +22% conversão)", "icon": "🏠", "trigger": {"type": "webhook", "name": "Lead imóvel"}, "nodes": [{"label": "Qualificar", "tool_name": "lead_score", "tool_args": {"lead": {"name": "{{json.name}}"}}, "output_key": "score"}, {"label": "Agendar", "tool_name": "http_request", "tool_args": {"url": "{{json.visit_url}}", "method": "POST", "body": {"lead": "{{json.name}}"}}, "depends_on": ["__prev__"], "output_key": "visita"}, {"label": "Notificar WhatsApp", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendText/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{json.json.phone}}", "textMessage": {"text": "Olá {{json.json.name}}, visita agendada! Qual melhor horário?"}}}, "depends_on": ["__prev__"], "output_key": "zap"}]},
    "ecommerce": {"name": "E-commerce — Recuperação carrinho", "description": "Abandono → WhatsApp cupom 10% → pedido (case R$18k/mês)", "icon": "🛒", "trigger": {"type": "webhook", "name": "Carrinho abandonado"}, "nodes": [{"label": "Enviar cupom", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendText/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{json.json.phone}}", "textMessage": {"text": "Seu carrinho expira! Cupom 10%: VOLTA10 {{json.json.link}} – Finalize agora 👉 {{json.json.checkout_url}}"}}}, "output_key": "cupom"}]},
    "whatsapp_boas_vindas": {"name": "WhatsApp — Boas-vindas", "description": "Novo contato WhatsApp → resposta automática + tag CRM (ideal pra quem começa)", "icon": "📱", "trigger": {"type": "webhook", "name": "Mensagem WhatsApp"}, "nodes": [{"label": "Resposta boas-vindas", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendText/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{json.json.phone|json.from_number}}", "textMessage": {"text": "Olá! 👋 Bem-vindo à {{json.empresa_nome}}. Como posso ajudar hoje? Digite 1-Vendas 2-Suporte"}}}, "output_key": "boasvindas"}]},
    "whatsapp_qualificacao": {"name": "WhatsApp — Qualificação SDR", "description": "Lead WhatsApp → qualifica com IA → distribui pra closer (BANT)", "icon": "🎯", "trigger": {"type": "webhook", "name": "Lead WhatsApp"}, "nodes": [{"label": "Qualificar com IA", "tool_name": "code", "tool_args": {"code": "msg=json.get('body','')\nscore= 90 if 'preço' in msg.lower() or 'valor' in msg.lower() else 50\noutput={'score':score, 'quente': score>70}"}, "output_key": "quali"}, {"label": "Notificar closer se quente", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendText/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{json.closer_phone}}", "textMessage": {"text": "Lead quente {{json.json.phone}} score {{outputs.quali.score}} — {{json.body}}"}}}, "depends_on": ["__prev__"], "condition": "outputs['quali']['quente']", "output_key": "alerta"}]},
    "whatsapp_handover": {"name": "WhatsApp — Handover humano", "description": "Detecta 'falar com humano' → pausa bot e notifica atendente (evita frustração)", "icon": "🙋", "trigger": {"type": "webhook", "name": "Pedido humano"}, "nodes": [{"label": "Detectar handover", "tool_name": "if_branch", "tool_args": {"condition": "'humano' in json.get('body','').lower() or 'atendente' in json.get('body','').lower()", "input": {"msg": "{{json.body}}"}}, "output_key": "precisa_humano"}, {"label": "Pausar bot + notificar", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendText/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{json.json.phone}}", "textMessage": {"text": "Te conectando com um humano em instantes 🙏 Aguarde..."}}}, "depends_on": ["__prev__"], "condition": "outputs['precisa_humano']", "output_key": "handover"}]},
    "whatsapp_template": {"name": "WhatsApp — Disparo com template Meta", "description": "Fora da janela 24h → usa template aprovado Meta (evita 131047)", "icon": "📋", "trigger": {"type": "webhook", "name": "Disparo template"}, "nodes": [{"label": "Enviar template", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendWhatsApp/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{json.json.phone}}", "type": "template", "template": {"name": "{{json.template|default('hello_world')}}", "language": {"code": "pt_BR"}, "components": [{"type": "body", "parameters": [{"type": "text", "text": "{{json.json.name}}"}]}]}}}, "output_key": "tpl"}]},
    "crm_followup_100": {"name": "CRM — Follow-up 100% IA + HITL", "description": "Cron 4h: fila CRM → WhatsApp follow-up automático. >R$5k vai pra aprovação (HITL)", "icon": "🔄", "trigger": {"type": "cron", "cron": "0 */4 * * *", "name": "Follow-up 4h"}, "nodes": [{"label": "Buscar fila CRM", "tool_name": "http_request", "tool_args": {"url": "{{json.queue_url}}", "method": "GET", "headers": {"Authorization": "Bearer {{json.crm_token}}"}}, "output_key": "fila"}, {"label": "Enviar follow-up", "tool_name": "http_request", "tool_args": {"url": "http://evolution:8080/message/sendText/{{json.instance}}", "method": "POST", "headers": {"apikey": "{{json.api_key}}"}, "body": {"number": "{{outputs.fila[0].phone}}", "textMessage": {"text": "Olá {{outputs.fila[0].name}}! Passando pra follow-up do seu interesse. Posso tirar dúvidas?"}}}, "depends_on": ["__prev__"], "output_key": "followup"}]},
}

_PLACEHOLDER_MARKERS = (
    "api.example.com",
    "example.com",
    "example.org",
    "example.net",
    "httpbin.org",
    "hooks.slack.com/services/seu",
    "seu/webhook",
)


def _walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _walk_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_strings(item)


def automation_template_readiness(tpl_id: str, tpl: dict) -> dict:
    """Truthful readiness checks; unknown external state stays a caveat."""
    blocked: list[str] = []
    caveats = ["External credentials, permissions, and destination availability are checked at runtime."]
    nodes = tpl.get("nodes") or []
    if not isinstance(nodes, list):
        blocked.append("nodes must be a list")
        nodes = []

    try:
        import aios.tools  # noqa: F401 - register built-ins
        from aios.tools.registry import TOOL_REGISTRY

        registered_tools = set(TOOL_REGISTRY)
    except Exception:
        registered_tools = set()
        blocked.append("tool registry could not be loaded")

    for index, node in enumerate(nodes, start=1):
        if not isinstance(node, dict):
            blocked.append(f"node {index}: invalid node")
            continue
        tool_name = node.get("tool_name")
        if tool_name and tool_name not in registered_tools:
            blocked.append(f"node {index}: unknown tool {tool_name}")
        for text in _walk_strings(node):
            lowered = text.lower()
            if "{{env." in lowered or "{{ env." in lowered:
                blocked.append(f"node {index}: unsupported env expression; use rendered config or credentials")
                break
            if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
                blocked.append(f"node {index}: placeholder URL or webhook; configure a real destination")
                break

    return {
        "id": tpl_id,
        "status": "blocked" if blocked else "runnable_with_caveats",
        "runnable": not blocked,
        "blocked": blocked,
        "caveats": caveats,
    }


def _require_role(user, allowed: list[str]):
    if user.role not in allowed and user.role != "superadmin":
        raise HTTPException(403, f"role {user.role} not allowed, need {allowed}")

# --- Triggers ---

@router.get("/workflows/{wf_id}/triggers")
async def list_triggers(wf_id: str, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id)):
    from aios.db.models import AutomationTrigger
    wf = await db.get(Workflow, wf_id)
    await verify_org_access_async(org_id, wf, db=db, source="api.automations.list_triggers")
    res = await db.execute(select(AutomationTrigger).where(AutomationTrigger.workflow_id == wf_id))
    return res.scalars().all()

@router.post("/workflows/{wf_id}/triggers")
async def create_trigger(wf_id: str, body: dict, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    _require_role(user, ["admin","org_admin"])
    from aios.db.models import AutomationTrigger
    wf = await db.get(Workflow, wf_id)
    await verify_org_access_async(org_id, wf, db=db, actor_id=user.id, source="api.automations.create_trigger")
    if wf is not None and wf.status == "archived":
        raise HTTPException(409, "workflow is archived")
    ttype = body.get("type")
    if ttype not in ("webhook","cron","event","manual","schedule"):
        raise HTTPException(400, "type must be webhook|cron|event|manual|schedule")
    if ttype == "schedule":
        ttype = "cron"
    cfg = body.get("config") or {}
    cron_expr = body.get("cron") or body.get("cron_expr") or cfg.get("cron")
    event_type = body.get("event_type") or cfg.get("event")
    webhook_path = None
    if ttype == "webhook":
        webhook_path = body.get("webhook_path") or f"wh_{uuid.uuid4().hex[:16]}"
        # ensure unique
        existing = (await db.execute(select(AutomationTrigger).where(AutomationTrigger.webhook_path==webhook_path))).scalars().first()
        if existing:
            webhook_path = f"wh_{uuid.uuid4().hex[:16]}"
    trig = AutomationTrigger(
        workflow_id=wf_id, org_id=org_id, type=ttype, name=body.get("name",""),
        config=cfg, webhook_path=webhook_path, cron_expr=cron_expr, event_type=event_type,
        is_active=body.get("is_active", True)
    )
    if ttype=="cron":
        if not isinstance(cron_expr, str) or not cron_expr.strip():
            raise HTTPException(400, "cron expression required")
        cron_expr = cron_expr.strip()
        trig.cron_expr = cron_expr
        try:
            from croniter import croniter
        except ImportError:
            croniter = None
        if croniter is not None:
            if not croniter.is_valid(cron_expr):
                raise HTTPException(400, f"invalid cron: {cron_expr}")
            base = datetime.now(timezone.utc)
            trig.next_run_at = croniter(cron_expr, base).get_next(datetime)
    if ttype=="event":
        if not isinstance(event_type, str) or not event_type.strip():
            raise HTTPException(400, "event_type required")
        event_type = event_type.strip()
        trig.event_type = event_type
    db.add(trig)
    if wf is not None and ttype != "manual" and body.get("is_active", True):
        wf.status = "active"
    await db.commit()
    await db.refresh(trig)
    return trig

@router.delete("/workflows/{wf_id}/triggers/{trig_id}")
async def delete_trigger(wf_id: str, trig_id: str, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    from aios.db.models import AutomationTrigger
    trig = await db.get(AutomationTrigger, trig_id)
    if not trig:
        raise HTTPException(404)
    await verify_org_access_async(org_id, trig, db=db, actor_id=user.id, source="api.automations.delete_trigger")
    if trig.workflow_id != wf_id:
        raise HTTPException(404)
    await db.delete(trig)
    await db.commit()
    return {"ok": True}

@router.patch("/workflows/{wf_id}/triggers/{trig_id}")
async def update_trigger(wf_id: str, trig_id: str, body: dict, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    from aios.db.models import AutomationTrigger
    trig = await db.get(AutomationTrigger, trig_id)
    if not trig:
        raise HTTPException(404)
    await verify_org_access_async(org_id, trig, db=db, actor_id=user.id, source="api.automations.update_trigger")
    if trig.workflow_id != wf_id:
        raise HTTPException(404)
    for k in ("name","is_active","config","cron_expr","event_type"):
        if k in body:
            setattr(trig, k, body[k])
    if "cron" in body:
        trig.cron_expr = body["cron"]
    if trig.type=="cron":
        if not isinstance(trig.cron_expr, str) or not trig.cron_expr.strip():
            raise HTTPException(400, "cron expression required")
        trig.cron_expr = trig.cron_expr.strip()
        try:
            from croniter import croniter
        except ImportError:
            croniter = None
        if croniter is not None:
            if not croniter.is_valid(trig.cron_expr):
                raise HTTPException(400, f"invalid cron: {trig.cron_expr}")
            base = datetime.now(timezone.utc)
            trig.next_run_at = croniter(trig.cron_expr, base).get_next(datetime)
    if trig.type=="event":
        if not isinstance(trig.event_type, str) or not trig.event_type.strip():
            raise HTTPException(400, "event_type required")
        trig.event_type = trig.event_type.strip()
    await db.commit()
    await db.refresh(trig)
    return trig

# --- Webhook dispatcher (public) ---
@router.api_route("/webhook/{path}", methods=["GET","POST","PUT","DELETE","PATCH"])
async def webhook_dispatch(path: str, request: Request):
    from aios.db.engine import async_session
    from aios.db.models import AutomationTrigger, Workflow
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    async with async_session() as sess:
        trig = (await sess.execute(select(AutomationTrigger).where(AutomationTrigger.webhook_path==path, AutomationTrigger.is_active==True))).scalars().first()
        if not trig:
            raise HTTPException(404, "webhook not found")
        wf = await sess.get(Workflow, trig.workflow_id, options=[selectinload(Workflow.nodes)])
        if not wf:
            raise HTTPException(404, "workflow not found")
        if wf.status != "active":
            raise HTTPException(409, "workflow is not active")
        if str(getattr(wf, "org_id", "") or "") != str(trig.org_id):
            logger.warning("webhook trigger %s skipped: workflow org mismatch", trig.id)
            raise HTTPException(404, "workflow not found")

        header_anomalies = _webhook_header_anomalies(request.headers)
        if header_anomalies:
            await _record_webhook_security_event(
                org_id=trig.org_id,
                workflow_id=wf.id,
                trigger_id=trig.id,
                reason="signature_header_anomaly",
                payload={"anomalies": header_anomalies, "webhook_path": path, "method": request.method},
            )

        try:
            body = await request.body()
        except Exception:
            body = b""
            await _record_webhook_security_event(
                org_id=trig.org_id,
                workflow_id=wf.id,
                trigger_id=trig.id,
                reason="body_read_failed",
                payload={"webhook_path": path, "method": request.method},
            )

        j = None
        ct = str(request.headers.get("content-type") or "").lower()
        body_text = body.decode(errors="replace") if body else ""
        looks_json = "json" in ct or body_text.lstrip().startswith(("{", "["))
        if body:
            try:
                j = json.loads(body_text)
            except Exception:
                j = None
                if looks_json:
                    await _record_webhook_security_event(
                        org_id=trig.org_id,
                        workflow_id=wf.id,
                        trigger_id=trig.id,
                        reason="malformed_json_payload",
                        payload={
                            "webhook_path": path,
                            "method": request.method,
                            "content_type": ct[:120],
                            "body_len": len(body),
                        },
                    )

        try:
            headers = {
                k: v
                for k, v in request.headers.items()
                # Authorization, cookies and signatures identify the caller, not
                # the event. Persisting them writes one tenant's (or an
                # attacker's) secrets into a workflow run row that other code
                # paths read back out.
                if k.lower() not in _SENSITIVE_WEBHOOK_HEADERS
            }
            query = dict(request.query_params)
        except Exception:
            headers, query = {}, {}

        payload = {
            "webhook_path": path,
            "method": request.method,
            "headers": headers,
            "query": query,
            "body": body_text[:5000] if body_text else "",
            "json": j,
        }
        # enqueue workflow run
        from aios.db.models import WorkflowRun
        try:
            run = WorkflowRun(
                workflow_id=wf.id,
                org_id=trig.org_id,
                status="pending",
                inputs={"input": json.dumps(payload)[:8000], "webhook": payload, "trigger_id": trig.id},
                conversation_id=None,
            )
            sess.add(run)
            await sess.commit()
            await sess.refresh(run)
        except Exception:
            await _record_webhook_security_event(
                org_id=trig.org_id,
                workflow_id=wf.id,
                trigger_id=trig.id,
                reason="dispatch_persist_failed",
                severity="high",
                payload={"webhook_path": path, "method": request.method},
            )
            raise

        # Business OS: proactive event — subscribed autonomous agents act.
        try:
            from aios.core.events import publish as _publish
            await _publish("automations.webhook", trig.org_id, {"webhook_path": path, "payload": payload})
        except Exception:
            pass

        try:
            from aios.tasks.queue import enqueue_job
            await enqueue_job("aios.tasks.jobs.workflow_run_job", {"workflow_id": wf.id, "run_id": run.id})
            run.status = "running"
            await sess.commit()
        except Exception:
            try:
                from aios.core.workflow import WorkflowDef, WorkflowNode as WNode, WorkflowEngine
                wdef = WorkflowDef(id=wf.id, name=wf.name, timeout=wf.timeout_seconds, entry_node=wf.entry_node_id)
                for n in wf.nodes:
                    wdef.nodes[n.id] = WNode(
                        id=n.id,
                        agent_id=n.agent_id,
                        tool_name=n.tool_name,
                        tool_args=n.tool_args or {},
                        depends_on=n.depends_on or [],
                        condition=n.condition,
                        output_key=n.output_key,
                        timeout=n.timeout_seconds,
                        on_failure=n.on_failure or "fail",
                        retry_count=n.retry_count or 0,
                    )
                eng = WorkflowEngine()
                res = await eng.run(wdef, run.id, json.dumps(payload))
                run.status = "done" if res.ok() else "failed"
                run.outputs = res.outputs
                run.node_status = res.node_status
                await sess.commit()
            except Exception:
                run.status = "failed"
                run.error = "webhook dispatch failed; see server log"
                await sess.commit()
                await _record_webhook_security_event(
                    org_id=trig.org_id,
                    workflow_id=wf.id,
                    trigger_id=trig.id,
                    reason="dispatch_execution_failed",
                    severity="high",
                    payload={"webhook_path": path, "method": request.method, "run_id": str(run.id)},
                )
                raise

        return {"ok": True, "run_id": run.id, "workflow_id": wf.id}

# --- Credentials ---

@router.get("/credentials")
async def list_credentials(db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id)):
    res = await db.execute(select(Credential).where(Credential.org_id==org_id))
    items = res.scalars().all()
    return [{"id": c.id, "name": c.name, "cred_type": c.cred_type, "extra_data": c.extra_data, "created_at": str(c.created_at)} for c in items]

@router.post("/credentials")
async def create_credential(body: dict, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    _require_role(user, ["admin","org_admin"])
    name = body.get("name")
    ctype = body.get("cred_type") or body.get("type")
    data = body.get("data") or body.get("value") or {}
    if not name or not ctype:
        raise HTTPException(400, "name and cred_type required")
    if not isinstance(data, dict):
        data = {"value": str(data)}
    enc = encrypt_secret(json.dumps(data))
    cred = Credential(org_id=org_id, name=name, cred_type=ctype, data_enc=enc, extra_data=body.get("extra_data") or {})
    db.add(cred)
    await db.commit()
    await db.refresh(cred)
    return {"id": cred.id, "name": cred.name, "cred_type": cred.cred_type}

@router.delete("/credentials/{cred_id}")
async def delete_credential(cred_id: str, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    cred = await db.get(Credential, cred_id)
    await verify_org_access_async(org_id, cred, db=db, actor_id=user.id, source="api.automations.delete_credential")
    await db.delete(cred)
    await db.commit()
    return {"ok": True}

@router.post("/credentials/{cred_id}/rotate")
async def rotate_credential(cred_id: str, body: dict, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    _require_role(user, ["admin","org_admin"])
    cred = await db.get(Credential, cred_id)
    await verify_org_access_async(org_id, cred, db=db, actor_id=user.id, source="api.automations.rotate_credential")
    data = body.get("data")
    reason = body.get("reason")
    if not isinstance(data, dict) or not isinstance(reason, str) or not reason.strip():
        raise HTTPException(400, "data object and reason required")
    from_version = cred.version or 1
    to_version = from_version + 1
    cred.data_enc = encrypt_secret(json.dumps(data))
    cred.version = to_version
    cred.rotated_at = datetime.now(timezone.utc)
    db.add(CredentialEvent(
        org_id=org_id,
        credential_id=cred.id,
        event="rotated",
        actor_user_id=user.id,
        from_version=from_version,
        to_version=to_version,
        details={"reason": reason},
    ))
    await db.commit()
    await db.refresh(cred)
    return {"id": cred.id, "version": cred.version, "rotated_at": cred.rotated_at}

@router.get("/credentials/{cred_id}/events")
async def credential_events(cred_id: str, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    cred = await db.get(Credential, cred_id)
    await verify_org_access_async(org_id, cred, db=db, actor_id=user.id, source="api.automations.credential_events")
    res = await db.execute(
        select(CredentialEvent)
        .where(CredentialEvent.credential_id == cred_id, CredentialEvent.org_id == org_id)
        .order_by(CredentialEvent.created_at.asc())
    )
    return [
        {
            "id": e.id,
            "event": e.event,
            "actor_user_id": e.actor_user_id,
            "actor_agent_id": e.actor_agent_id,
            "from_version": e.from_version,
            "to_version": e.to_version,
            "details": e.details,
            "created_at": str(e.created_at),
        }
        for e in res.scalars().all()
    ]

@router.get("")
async def list_automations(db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id)):
    """List automations (workflows) in the org. Safe minimal shape for reference checks."""
    res = await db.execute(select(Workflow).where(Workflow.org_id == org_id).order_by(Workflow.created_at.desc()))
    items = res.scalars().all()
    return [
        {
            "id": w.id, "name": w.name or "", "description": w.description or "",
            "status": w.status or "draft", "entry_node_id": w.entry_node_id,
            "org_id": w.org_id, "created_at": w.created_at,
        }
        for w in items
    ]

@router.get("/executions")
async def list_executions(db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), limit: int = 20):
    res = await db.execute(select(WorkflowRun).where(WorkflowRun.org_id==org_id).order_by(WorkflowRun.created_at.desc()).limit(limit))
    return res.scalars().all()

@router.get("/templates")
async def list_templates():
    return [
        {"id": k, **{kk: vv for kk, vv in v.items() if kk != "nodes"}}
        | {"node_count": len(v.get("nodes", [])) if isinstance(v.get("nodes"), list) else 0, "readiness": automation_template_readiness(k, v)}
        for k, v in AUTOMATION_TEMPLATES.items()
    ]

@router.post("/templates/{tpl_id}/create")
async def create_from_template(tpl_id: str, body: dict = {}, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    _require_role(user, ["admin","org_admin"])
    from aios.db.models import AutomationTrigger, WorkflowNode
    tpl = AUTOMATION_TEMPLATES.get(tpl_id)
    if not tpl:
        raise HTTPException(404, "template not found")
    readiness = automation_template_readiness(tpl_id, tpl)
    if not readiness["runnable"]:
        raise HTTPException(422, {"message": "template is not ready", "readiness": readiness})
    name = body.get("name") or tpl["name"]
    wf = Workflow(org_id=org_id, name=name, description=tpl["description"], timeout_seconds=120, status="active")
    db.add(wf)
    await db.flush()
    prev_id = None
    for nd in cast(list, tpl.get("nodes", [])):
        deps = []
        if nd.get("depends_on") == ["__prev__"] and prev_id:
            deps = [prev_id]
        elif nd.get("depends_on"):
            deps = [d for d in nd["depends_on"] if d != "__prev__"]
        node = WorkflowNode(workflow_id=wf.id, label=nd.get("label",""), tool_name=nd.get("tool_name"), tool_args=nd.get("tool_args",{}), depends_on=deps, condition=nd.get("condition"), output_key=nd.get("output_key","result"))
        db.add(node)
        await db.flush()
        prev_id = node.id
    trig_cfg = dict(cast(dict, tpl.get("trigger", {})))
    ttype = trig_cfg.pop("type", "webhook")
    _pol = {
        "concurrency_policy": trig_cfg.get("concurrency_policy") if trig_cfg.get("concurrency_policy") in ("skip_if_active", "coalesce_if_active", "always_enqueue") else "skip_if_active",
        "catch_up_policy": trig_cfg.get("catch_up_policy") if trig_cfg.get("catch_up_policy") in ("skip_missed", "enqueue_missed_with_cap") else "skip_missed",
    }
    if ttype == "webhook":
        trig = AutomationTrigger(workflow_id=wf.id, org_id=org_id, type="webhook", name=trig_cfg.get("name",""), config=trig_cfg, webhook_path=f"wh_{uuid.uuid4().hex[:16]}", is_active=True, **_pol)
        db.add(trig)
    elif ttype == "cron":
        cron_expr = trig_cfg.get("cron", "0 9 * * *")
        trig = AutomationTrigger(workflow_id=wf.id, org_id=org_id, type="cron", name=trig_cfg.get("name",""), config=trig_cfg, cron_expr=cron_expr, is_active=True, **_pol)
        try:
            from croniter import croniter
            trig.next_run_at = croniter(cron_expr, datetime.now(timezone.utc)).get_next(datetime)
        except Exception:
            pass
        db.add(trig)
    await db.commit()
    await db.refresh(wf)
    return {"id": wf.id, "name": wf.name, "template": tpl_id}

# --- Event trigger helper (internal) ---
async def fire_event_triggers(event_type: str, org_id: str, payload: dict):
    from aios.db.engine import async_session
    from aios.db.models import AutomationTrigger, Workflow
    from sqlalchemy.orm import selectinload
    async with async_session() as sess:
        trigs = (await sess.execute(select(AutomationTrigger).where(AutomationTrigger.org_id==org_id, AutomationTrigger.type=="event", AutomationTrigger.event_type==event_type, AutomationTrigger.is_active==True))).scalars().all()
        for trig in trigs:
            wf = await sess.get(Workflow, trig.workflow_id, options=[selectinload(Workflow.nodes)])
            if not wf or wf.status != "active":
                continue
            if str(getattr(wf, "org_id", "") or "") != str(org_id):
                logger.warning("event trigger %s skipped: workflow org mismatch", trig.id)
                continue
            from aios.db.models import WorkflowRun
            run = WorkflowRun(workflow_id=wf.id, org_id=org_id, status="pending", inputs={"input": json.dumps(payload)[:8000], "event": payload, "trigger_id": trig.id})
            sess.add(run)
            await sess.commit()
            await sess.refresh(run)
            try:
                from aios.tasks.queue import enqueue_job
                await enqueue_job("aios.tasks.jobs.workflow_run_job", {"workflow_id": wf.id, "run_id": run.id})
            except Exception:
                logger.exception("workflow run %s: enqueue failed", run.id)
                run.status = "failed"
                run.error = "enqueue failed; see server log"
                await sess.commit()
