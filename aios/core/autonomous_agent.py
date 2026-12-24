"""Autonomous Agent — 100% autônomo com HITL se necessário.

Implementa ReAct + Reflexion (Shinn et al. 2023) + U-Mem dual-buffer.
Loop: Thought → Action (tool) → Observation → Evaluator → Reflection → Retry (max 3 trials)
Custo zero (verbal, sem fine-tuning). HITL apenas quando necessário.

Referências: Reflexion, ReAct, ReflAct, ELL, U-Mem, Agentic Memory
"""

import asyncio
import json
import logging
from typing import Dict, List

from aios.core.agent import AgentRuntime
from aios.core.agent_events import emit_trial_event
from aios.core.providers import STREAM_ERROR, STREAM_TOKEN, STREAM_TOOL_CALL
from aios.db.models import Agent as AgentModel

logger = logging.getLogger(__name__)

MAX_TRIALS = 3
HITL_VALUE_THRESHOLD = 5000  # R$5k
HITL_CONFIDENCE_THRESHOLD = 0.4
_HITL_RESUME_KEY = "autonomous_hitl_resumed"  # durable one-shot claim

# Greeting menus (single-agent direct binding path). Opening line mirrors
# the homepage assistant welcome (api/public_chat._WELCOME_BY_LANG) so
# Telegram sounds like the site chat — warm, direct, one human question.
# Footer lines MUST match MENU_MARKERS in core/orchestrator.py (choice
# detection and inline-button language key off them) — do not reword.
_GREETING_MENU_PT = (
    "Oi! Que bom ter você aqui. Sou o assistente virtual da Pixor. "
    "Me conta um pouco sobre o seu negócio — o que você procura ou onde sua empresa mais precisa de ajuda hoje?\n\n"
    "1️⃣ Quero conhecer a solução\n"
    "2️⃣ Já sou cliente e preciso de ajuda (suporte)\n"
    "3️⃣ Quero preços e uma proposta\n"
    "4️⃣ Renovação ou minha conta (pós-venda)\n\n"
    "Responda com o número ou me conte o que você precisa."
)
_GREETING_MENU_EN = (
    "Hey! Good to have you here. I'm Pixor's virtual assistant. "
    "Tell me a little about your business — what are you looking for, or where does your company need the most help today?\n\n"
    "1️⃣ I want to explore the solution\n"
    "2️⃣ I'm already a customer and need help (support)\n"
    "3️⃣ I want pricing and a proposal\n"
    "4️⃣ Renewal or my account (post-sale)\n\n"
    "Reply with the number or tell me what you need."
)
_GREETING_MENU_ES = (
    "¡Hola! Qué bueno tenerte por aquí. Soy el asistente virtual de Pixor. "
    "Cuéntame un poco sobre tu negocio — ¿qué buscas o en qué necesita más ayuda tu empresa hoy?\n\n"
    "1️⃣ Quiero conocer la solución\n"
    "2️⃣ Ya soy cliente y necesito ayuda (soporte)\n"
    "3️⃣ Quiero precios y una propuesta\n"
    "4️⃣ Renovación o mi cuenta (postventa)\n\n"
    "Responde con el número o dime qué necesitas."
)

_LANG_WORDS = {
    "Portuguese": {
        "de", "do", "da", "para", "com", "sem", "quero", "preciso", "gostaria",
        "obrigado", "obrigada", "preco", "proposta", "cliente", "ajuda",
        "problema", "conta", "plano", "vendas", "comprar", "sim", "nao",
        "muito", "pra", "voce", "meu", "minha", "estou", "tem", "fazer",
        "quando", "onde", "como", "mes", "vem", "hoje", "amanha", "agora",
        "sou", "tenho", "ja", "tambem", "depois", "entao", "semana",
    },
    "English": {
        "the", "i", "you", "my", "need", "want", "please", "thanks", "thank",
        "help", "price", "pricing", "proposal", "quote", "account", "support",
        "problem", "yes", "how", "what", "when", "can", "could", "would",
        "buy", "solution", "product", "learn",
    },
    # "que"/"como" excluded here: both languages use them, and a lone "que"
    # (e.g. PT "mês que vem") used to score Spanish-only and flip the reply
    # language mid-conversation (prod 2026-12-14).
    "Spanish": {
        "el", "la", "los", "las", "un", "una", "yo", "mi", "necesito",
        "quiero", "gracias", "hola", "precio", "propuesta", "cuenta",
        "soporte", "si", "cuando", "puedo", "comprar",
        "solucion", "producto", "ayuda", "soy", "tengo", "viene", "hoy",
        "manana", "ahora", "tambien", "buscas",
    },
}


def _language_scores(text: str):
    """(scores, tokens) per language from stopword overlap."""
    from aios.core.orchestrator import _normalize_chat_text

    tokens = _normalize_chat_text(text).split()
    scores = {lang: len(set(tokens) & words) for lang, words in _LANG_WORDS.items()}
    return scores, tokens


def _detect_reply_language(text: str) -> str | None:
    """Best-effort customer language from stopwords. Confident only:
    unique top score >=2, or a lone distinctive word in a short message."""
    scores, tokens = _language_scores(text)
    if not tokens:
        return None
    best = max(scores, key=scores.get)
    top = scores[best]
    winners = [lang for lang, s in scores.items() if s == top]
    if len(winners) != 1:
        return None
    if top >= 2:
        return best
    if top == 1 and len(tokens) <= 3:
        return best
    return None


async def _conversation_language(db, conversation_id: str) -> str | None:
    """Established language of this conversation from recent turns.

    User turns win (the customer's own words); assistant turns only fill
    in when no user turn detects. Most recent detections break ties. This
    continuity beats a weak 1-word guess on the current message — the
    classic flip was PT "mês que vem" scoring Spanish via lone "que".
    """
    if db is None or not conversation_id:
        return None
    try:
        from sqlalchemy import select

        from aios.db.models import Message

        for role in ("user", "assistant"):
            rows = (
                await db.execute(
                    select(Message.content)
                    .where(
                        Message.conversation_id == conversation_id,
                        Message.role == role,
                    )
                    .order_by(Message.created_at.desc())
                    .limit(6)
                )
            ).scalars().all()
            votes: list[str] = []
            for content in rows:
                lang = _detect_reply_language(str(content or ""))
                if lang:
                    votes.append(lang)
            if votes:
                return max(votes, key=votes.count)
    except Exception:
        return None
    return None


class Evaluator:
    """Heurística para detectar falha sem ground truth."""

    def evaluate(self, trajectory: List[dict], response: str, tool_calls: List[dict] | None) -> Dict:
        """Retorna {success: bool, reason: str, confidence: float}."""
        text = (response or "").lower()

        # Caso 1: alucinação — prometeu valor sem chamar tool de cálculo
        if any(kw in text for kw in ["r$ 10k", "r$10k", "preço 10k"]) and not tool_calls:
            return {"success": False, "reason": "Alucinação: prometeu valor sem consultar tool calculator/crm", "confidence": 0.2}

        # Caso 2: ineficiente — 3+ turns sem tool quando deveria chamar
        if len(trajectory) >= 6 and not tool_calls:
            # Se deveria ter chamado lead_score/calculator mas não chamou
            if "tá caro" in text or "caro" in str(trajectory).lower():
                return {"success": False, "reason": "Ineficiente: não chamou tool para objeção de preço", "confidence": 0.3}

        # Caso 3: resposta vazia. Short-but-real replies ("Oi! Tudo bem?")
        # are successes — failing them here retried a greeting 3x and
        # escalated it to HITL. Sub-4-char STT noise is Caso 6 below.
        if not response or not response.strip():
            return {"success": False, "reason": "Resposta vazia", "confidence": 0.1}

        # Caso 4: tool error
        if tool_calls and any("Tool error" in str(t) for t in tool_calls):
            return {"success": False, "reason": "Tool error", "confidence": 0.2}

        # Caso 5: sem próxima ação quando deveria oferecer
        if "tá caro" in str(trajectory).lower() and "agendar" not in text and "reunião" not in text and "calcular" not in text:
            return {"success": False, "reason": "Objeção não contornada: sem oferecer próxima ação (agendamento/ROI)", "confidence": 0.3}

        # Caso 6: STT low confidence (voz) — "tacaro", texto muito curto, sem espaços
        # Heurística para Whisper/Kokoro STT errors
        trajectory_str = str(trajectory).lower()
        user_text = str(trajectory[-1].get("response", "") if trajectory else "") + " " + text
        # Detecta STT errors comuns
        if any(err in user_text for err in ["tacaro", "ta caro", "to caro"]) and "tá caro" not in user_text:
            return {"success": False, "reason": "STT: possível erro de transcrição (tacaro vs tá caro), pedir para repetir", "confidence": 0.2}
        if len(text.strip()) > 0 and len(text.strip()) < 4 and text.strip().lower() not in ["oi", "ok", "sim", "não", "ola"]:
            return {"success": False, "reason": "STT: texto muito curto, possível erro de transcrição, pedir para repetir", "confidence": 0.2}

        # Caso 7: fora da janela 24h (131047) — precisa template
        if "131047" in str(trajectory).lower() or "131047" in text or "outside 24h" in trajectory_str or "window" in trajectory_str and "template" in text:
            return {"success": False, "reason": "Fora da janela 24h (131047) — trocar para template aios_reengajamento_1 (Utility, pt_BR) com params [nome, empresa, assunto]", "confidence": 0.2}
        if "template" in trajectory_str and "131047" in str(trajectory):
            return {"success": False, "reason": "Template 131047 — usar whatsapp_template com aios_reengajamento_1", "confidence": 0.2}

        return {"success": True, "reason": "ok", "confidence": 0.85}


# The reflection prompt is a fixed boilerplate plus a trajectory truncated to
# 3000 chars and a failure reason, so its size is bounded and known: ~4k chars,
# or ~1k tokens at the 4-chars-per-token estimate the router uses elsewhere.
_REFLECTION_CTX_TOKENS = 1_000


class Reflector:
    """Gera reflexão verbal para corrigir falha."""

    def __init__(self, agent: AgentModel):
        from aios.core.providers import get_provider
        from aios.core.router import (
            ROLE_MIN_TIER,
            TIERS,
            floor_from_extra,
            is_routable,
            route,
        )

        # A reflection is a fixed-format two-sentence self-critique with no
        # tools and no external effect. It was inheriting the agent's own
        # model, so a gpt-4o agent paid frontier prices for it on every failed
        # run. Routed instead of hardcoded, so it respects `min_tier` when an
        # operator has asked for a quality floor.
        role = getattr(agent, "agent_type", None)
        floors = [agent.llm_config.get("min_tier"), floor_from_extra(agent.extra_data)]
        if role:
            floors.append(ROLE_MIN_TIER.get(role))
        routable_floors = [tier for tier in floors if is_routable(tier)]
        min_tier = max(routable_floors, key=TIERS.index) if routable_floors else None
        max_tier = agent.llm_config.get("max_tier")
        if min_tier and is_routable(max_tier) and TIERS.index(min_tier) > TIERS.index(max_tier):
            min_tier = max_tier
        decision = route(
            agent.llm_config.get("model", "openai/gpt-4o"),
            role=role,
            context_tokens=_REFLECTION_CTX_TOKENS,
            tools=None,
            autonomy="autonomous",
            min_tier=min_tier,
        )
        self.llm = get_provider(decision.model)
        self.agent = agent
        self.model = decision.model

    async def reflect(self, evaluation: Dict, trajectory: List[dict], user_message: str) -> str:
        """Chama LLM para gerar reflexão 2-shot."""
        prompt = f"""Você é um crítico que reflete sobre falha de agente.

Tarefa: {user_message}
Trajetória: {json.dumps(trajectory[-4:], ensure_ascii=False)[:3000]}
Falha: {evaluation['reason']}

Gere reflexão em 2 frases: 1) o que errou, 2) o que fazer diferente. Seja específico e acionável.
Exemplo: "Errei ao prometer preço sem calcular ROI. Próxima: chamar calculator (8000 vs 249) antes de responder."
Reflexão:"""
        try:
            resp = await self.llm.chat_retry(
                messages=[{"role": "user", "content": prompt}],
                model=self.model,
                temperature=0.7,
                max_tokens=300,
            )
            reflection = resp.get("content", "").strip()
            if len(reflection) < 20:
                reflection = f"Falha: {evaluation['reason']}. Próxima: verificar tools antes de responder."
            return reflection
        except Exception as e:
            logger.warning("Reflection failed: %s", e)
            return f"Falha: {evaluation['reason']}. Tentar abordagem diferente."


class AutonomousAgent:
    """Wrapper 100% autônomo com HITL."""

    def __init__(
        self,
        agent: AgentModel,
        db_session_factory=None,
        attribution: dict | None = None,
    ):
        self.agent = agent
        self.runtime = AgentRuntime(agent, db_session_factory, attribution=attribution)
        self.evaluator = Evaluator()
        self.reflector = Reflector(agent)
        self.max_trials = agent.governance_config.get("max_trials", MAX_TRIALS) if agent.governance_config else MAX_TRIALS
        # HITL config — só quando realmente não pode resolver ou exige aprovação humana
        gov = agent.governance_config or {}
        self.hitl_enabled = gov.get("hitl_enabled", True)
        self.hitl_value_threshold = gov.get("hitl_value_threshold", HITL_VALUE_THRESHOLD)
        self.hitl_discount_threshold = gov.get("hitl_discount_threshold", 10)  # % desconto que exige aprovação

    async def run(
        self,
        conversation_id: str,
        user_message: str,
        db=None,
        emit=None,
    ) -> str:
        """Loop autônomo até done verificado ou HITL.

        ``emit`` is an optional async callback receiving each event as it
        happens. It exists so the agent canvas can show trial boundaries and
        live tokens; the default keeps the historical drain-only behaviour.
        """
        # Pure-greeting fast path: no LLM round-trip. A bare "oi"/"hello"
        # used to burn 60s+ of tool iterations (then screen-out + retries)
        # before the customer got anything. The canned greeting invites
        # the actual request; intent handling happens next turn.
        _orig_message = user_message
        _menu_lang: str | None = None
        _menu_role: str | None = None
        try:
            from aios.core.orchestrator import (
                MENU_MARKERS,
                MENU_ROLE_LABELS,
                _is_greeting_only,
                _menu_choice_role,
                _normalize_chat_text,
            )

            # Chat channels only: Slack/dashboard greetings go to the normal
            # run (team front-desk menu handles Telegram via _frontdesk_turn;
            # this fast path is the single-agent fallback for direct bindings).
            _chan = None
            if db is not None and conversation_id:
                try:
                    from aios.db.models import Conversation as _ConvModel

                    _conv0 = await db.get(_ConvModel, conversation_id)
                    _chan = getattr(_conv0, "channel", "") or ""
                except Exception:
                    _chan = None
            if _is_greeting_only(user_message) and (
                _chan is None or _chan in ("telegram", "whatsapp", "evolution")
            ):
                t = _normalize_chat_text(user_message)
                if t.startswith(("hello", "hi", "good morning", "good afternoon", "good evening", "good night", "hey")):
                    greeting = _GREETING_MENU_EN
                elif t.startswith(("hola", "buenos dias", "buenas tardes", "buenas noches")):
                    greeting = _GREETING_MENU_ES
                else:
                    greeting = _GREETING_MENU_PT
                if emit is not None:
                    await emit({"type": STREAM_TOKEN, "content": greeting})
                return greeting

            # Menu-choice follow-up on the single-agent path: if our last
            # reply was the greeting menu, inject the chosen role so this
            # turn answers in that capacity (sales/support/closing/renewal).
            if db is not None and conversation_id:
                try:
                    from sqlalchemy import select

                    from aios.db.models import Message

                    _last = (
                        await db.execute(
                            select(Message.content)
                            .where(Message.conversation_id == conversation_id, Message.role == "assistant")
                            .order_by(Message.created_at.desc())
                        )
                    ).scalars().first()
                    if _last:
                        _low = str(_last).lower()
                        for _marker, _mlang in MENU_MARKERS:
                            if _marker in _low:
                                _menu_lang = _mlang
                                _role = _menu_choice_role(user_message, ["sdr", "support", "closer", "cs"])
                                _menu_role = _role
                                if _role:
                                    # Load the role skill (specialist playbook
                                    # stored as a published skill) so the single
                                    # orchestrator answers in that capacity this
                                    # turn — role isolation without a team.
                                    _skill_text = ""
                                    try:
                                        from aios.core.skills import skill_store as _ss

                                        _org = getattr(self.agent, "org_id", "") or ""
                                        for _s in await _ss.list(
                                            agent_id=getattr(self.agent, "id", ""),
                                            org_id=_org,
                                            limit=200,
                                        ):
                                            if getattr(_s, "name", "") == f"role:{_role}":
                                                _skill_text = getattr(_s, "content", "") or ""
                                                try:
                                                    await _ss.increment_usage(_s.id, org_id=_org)
                                                except Exception:
                                                    pass
                                                break
                                    except Exception:
                                        _skill_text = ""
                                    # Option 1 (sales): open by name — warm,
                                    # personal first contact (owner ask
                                    # 2026-12-11). Name rides in the user
                                    # Message.extra_data from the channel.
                                    _cust_name = ""
                                    if _role == "sdr":
                                        try:
                                            _x = (
                                                await db.execute(
                                                    select(Message.extra_data)
                                                    .where(
                                                        Message.conversation_id == conversation_id,
                                                        Message.role == "user",
                                                    )
                                                    .order_by(Message.created_at.desc())
                                                )
                                            ).scalars().first()
                                            if isinstance(_x, dict):
                                                _cust_name = str(
                                                    _x.get("from_name") or _x.get("pushName") or ""
                                                ).strip()
                                        except Exception:
                                            _cust_name = ""
                                    _name_first = (
                                        f"\n[Personalize: open your reply with the customer's first name ({_cust_name}) "
                                        f"as the very first word — e.g. '{_cust_name}, ...' in their language — then continue warmly.]"
                                        if _cust_name
                                        else ""
                                    )
                                    if _skill_text:
                                        user_message = (
                                            f"[initial menu] The customer chose: {MENU_ROLE_LABELS[_role]}. "
                                            f"Load and follow this role skill for this turn:\n\n"
                                            f"[SKILL: {_role}]\n{_skill_text}\n\n"
                                            f"Their message: {user_message}{_name_first}"
                                        )
                                    else:
                                        user_message = (
                                            f"[initial menu] The customer chose: {MENU_ROLE_LABELS[_role]}. "
                                            f"Their message: {user_message}{_name_first}"
                                        )
                                break
                except Exception:
                    pass
        except Exception:
            pass

        # Lead-qualification continuity: the SDR skill is injected on the
        # menu-choice turn, but qualification spans many turns (pain →
        # email → size → timeline → decision → budget). Without re-injection
        # later turns drift off the methodology criteria (BANT/GPCT order,
        # lead_score thresholds, stage mapping). While this conversation is
        # in an SDR flow — menu choice this turn, an earlier SDR menu label,
        # or an SDR-intent first message — keep the skill in context.
        if _menu_role is None and db is not None and conversation_id:
            try:
                from sqlalchemy import select as _sel2

                from aios.db.models import Message as _Msg2

                _in_sdr_flow = False
                try:
                    from aios.core.orchestrator import _menu_choice_role as _mcr

                    _in_sdr_flow = _mcr(_orig_message, ["sdr", "support", "closer", "cs"]) == "sdr"
                except Exception:
                    _in_sdr_flow = False
                if not _in_sdr_flow:
                    _sdr_labels = {
                        "quero conhecer a solução",
                        "i want to explore the solution",
                        "quiero conocer la solución",
                    }
                    _recent_user = (
                        await db.execute(
                            _sel2(_Msg2.content)
                            .where(
                                _Msg2.conversation_id == conversation_id,
                                _Msg2.role == "user",
                            )
                            .order_by(_Msg2.created_at.desc())
                            .limit(6)
                        )
                    ).scalars().all()
                    _in_sdr_flow = any(
                        str(c or "").strip().lower() in _sdr_labels for c in _recent_user
                    )
                if _in_sdr_flow:
                    from aios.core.skills import skill_store as _ss2

                    _org2 = getattr(self.agent, "org_id", "") or ""
                    for _s2 in await _ss2.list(
                        agent_id=getattr(self.agent, "id", ""), org_id=_org2, limit=200
                    ):
                        if getattr(_s2, "name", "") == "role:sdr" and getattr(_s2, "content", ""):
                            user_message = (
                                "[qualification flow] Keep following the SDR methodology skill "
                                "this turn — BANT/GPCT criteria, one question at a time, "
                                "lead_score thresholds and stage mapping from the skill:\n\n"
                                f"[SKILL: sdr]\n{_s2.content}\n\n"
                                f"Their message: {user_message}"
                            )
                            break
            except Exception:
                pass

        # Reply in the customer's language. A confident detection on this
        # message wins; otherwise the conversation's established language
        # beats a weak 1-word guess (PT "mês que vem" once flipped to ES);
        # menu language is the last fallback for bare choices like "2".
        _reply_lang = None
        _scores, _toks = _language_scores(_orig_message)
        if _toks:
            _best = max(_scores, key=_scores.get)
            _top = _scores[_best]
            if _top >= 2 and sum(1 for s in _scores.values() if s == _top) == 1:
                _reply_lang = _best
        if _reply_lang is None:
            _reply_lang = await _conversation_language(db, conversation_id)
        if _reply_lang is None:
            _reply_lang = _detect_reply_language(_orig_message) or _menu_lang
        if _reply_lang:
            user_message = (
                f"[Customer language: {_reply_lang}. Always reply in {_reply_lang}.]\n{user_message}"
            )

        # Chat brevity on messaging channels only (Telegram/WhatsApp text):
        # screenshot failure was a 600-word wall with 5 questions + process
        # narration. Slack/dashboard keep long-form structured answers.
        if db is not None and conversation_id:
            try:
                from aios.db.models import Conversation

                _conv = await db.get(Conversation, conversation_id)
                if getattr(_conv, "channel", "") in ("telegram", "whatsapp", "evolution"):
                    user_message = (
                        "[Chat style: write like a person texting a customer, same voice as "
                        "the Pixor homepage assistant — warm, direct, specific. Max ~120 words, "
                        "short paragraphs, ONE question at the end. Start with substance (or the "
                        "customer's name when known), never filler openers (Perfeito/Great/Of course), "
                        "no corporate buzzwords (solução completa, potencializar, impulsione, jornada, "
                        "leverage, streamline), never narrate tools/playbooks/searches, no markdown ** "
                        "or headers. Concrete beats generic: name the thing, the number, the next step.]\n"
                        + user_message
                    )
            except Exception:
                pass

        reflections: List[str] = []
        trajectory: List[dict] = []
        last_response = ""
        last_tool_calls = None

        # ICM-X bounded context is loaded once per run, not per trial.
        stage = getattr(self.runtime, "stage", None)
        if stage is not None and stage.loaded_context:
            user_message = f"[ICM Context]\n{stage.loaded_context}\n\n{user_message}"

        for trial in range(1, self.max_trials + 1):
            # Injeta reflexões anteriores no contexto
            augmented_message = user_message
            if reflections:
                augmented_message = f"[Reflexões anteriores: {' | '.join(reflections[-2:])}]\n\n{user_message}"

            # Executa via AgentRuntime
            try:
                # Reflections reach the model through `augmented_message` above.
                # They used to be appended to `self.agent.system_prompt` instead
                # and restored afterwards — but `self.agent` is the ORM row the
                # caller's session owns, and AgentRuntime commits that session
                # mid-run, so SQLAlchemy autoflushed the reflection text into
                # agents.system_prompt and the customer's deployed prompt was
                # permanently overwritten. One injected copy, no mutation.
                if emit is not None:
                    await emit(
                        emit_trial_event(
                            self.agent, trial, self.max_trials, conversation_id
                        )
                    )

                # Stream the inner runtime rather than draining it, so tokens
                # reach the canvas as they are produced. AgentRuntime.run() was
                # exactly this drain, so behaviour is otherwise unchanged.
                chunks: List[str] = []
                turn_chunks: List[str] = []
                trial_tool_calls: List[dict] = []
                stream_errors: List[str] = []
                from datetime import datetime, timezone

                _trial_started_at = datetime.now(timezone.utc).replace(tzinfo=None)
                async for _ev in self.runtime.run_stream(
                    conversation_id, augmented_message, db
                ):
                    if _ev.get("type") == STREAM_TOKEN:
                        chunks.append(_ev.get("content", ""))
                        turn_chunks.append(_ev.get("content", ""))
                    elif _ev.get("type") == STREAM_TOOL_CALL:
                        # Collected so Evaluator case 4 can actually see a tool
                        # error. It was declared and never assigned, so
                        # `last_tool_calls` was always None and the check was
                        # dead code: a run whose tool returned "Tool error: ..."
                        # was judged a success and the bad answer shipped.
                        trial_tool_calls.extend(_ev.get("tool_calls") or [])
                        # Text before a tool call is narration, not the answer:
                        # keeping it concatenated an earlier draft with the
                        # final reply (the model often re-asks the same
                        # question). The delivered answer is the text after the
                        # last tool call; with none, fall back to everything.
                        turn_chunks.clear()
                    elif _ev.get("type") == STREAM_ERROR:
                        # AgentRuntime reports provider, budget, health and
                        # guardrail failures as events. Dropping them made a
                        # failed call indistinguishable from an empty model
                        # answer, so retries all repeated the same failure and
                        # the eventual HITL message contained no useful cause.
                        error = str(_ev.get("error") or "runtime stream failed").strip()
                        if error:
                            stream_errors.append(error[:500])
                    if emit is not None:
                        await emit(_ev)
                response = "".join(turn_chunks).strip() or "".join(chunks)
                if len(response.strip()) < 20 and db is not None and conversation_id:
                    # The runtime persists its final text as a Message even
                    # when no token events reach us (tool-call iterations,
                    # syscall streaming): empty chunks != empty answer.
                    # Prod Telegram /start: runtime saved greetings every
                    # trial while we collected "" and escalated to HITL.
                    try:
                        from sqlalchemy import select as _sel

                        from aios.db.models import Message as _Msg

                        _row = (
                            await db.execute(
                                _sel(_Msg.content)
                                .where(
                                    _Msg.conversation_id == conversation_id,
                                    _Msg.role == "assistant",
                                    _Msg.created_at >= _trial_started_at,
                                )
                                .order_by(_Msg.created_at.desc())
                            )
                        ).scalars().first()
                        if _row and str(_row).strip():
                            response = str(_row)
                    except Exception:
                        pass
                if trial_tool_calls:
                    last_tool_calls = trial_tool_calls

                # Captura trajectory
                trajectory.append({"trial": trial, "response": response[:500], "success": False, "reason": ""})

                # Avalia. A partial response followed by a stream error is
                # still a failed trial; never deliver it as a complete answer.
                evaluation = self.evaluator.evaluate(trajectory, response, last_tool_calls)
                if stream_errors:
                    evaluation = {
                        "success": False,
                        "reason": f"Falha no runtime: {stream_errors[-1]}",
                        "confidence": 0.0,
                    }
                    if not response:
                        response = f"Erro técnico no agente: {stream_errors[-1]}"
                        trajectory[-1]["response"] = response[:500]
                logger.info("Autonomous trial %d/%d: success=%s reason=%s", trial, self.max_trials, evaluation["success"], evaluation["reason"])
                trajectory[-1]["success"] = evaluation["success"]
                trajectory[-1]["reason"] = evaluation["reason"]
                trajectory[-1]["confidence"] = evaluation.get("confidence", 0)

                # HITL check: valor > threshold
                needs_hitl = self.hitl_enabled and self._needs_hitl(response, _orig_message)

                # Falha: gera reflexão antes do trace, para a entry mostrar
                # a própria reflexão (não a do trial anterior).
                reflection = ""
                if not evaluation["success"] and not needs_hitl:
                    reflection = await self.reflector.reflect(evaluation, trajectory, user_message)
                    reflections.append(reflection)
                    logger.info("Reflection %d: %s", trial, reflection[:200])

                # Trace written once, with the final verdict. The old
                # append-"pending" + patch-in-a-second-session left every
                # entry stuck at "✗ Falha — pending" when the patch failed.
                await self._append_trace(db, conversation_id, {
                    "trial": trial,
                    "response": response[:300],
                    "success": evaluation["success"],
                    "reason": "hitl" if needs_hitl else evaluation["reason"],
                    "confidence": evaluation.get("confidence", 0),
                    "reflection": reflection,
                })

                if needs_hitl:
                    hitl_id = await self._create_hitl(conversation_id, user_message, response, db)
                    return f"⏸️ [HITL] Ação requer aprovação humana (ID: {hitl_id}). Valor > R${self.hitl_value_threshold}. Aguardando aprovação."

                if evaluation["success"]:
                    # Extrai skill se sucesso após retry (aprendizado)
                    if trial > 1 and reflections:
                        await self._extract_skill(user_message, trajectory, reflections, db)
                    # Consolidation: hot buffer -> long term (simplificado)
                    await self._consolidate_memory(conversation_id, reflections, db, user_message)
                    return response

                last_response = response

                # Pequeno delay para não spammar
                await asyncio.sleep(0.5)

            except Exception as e:
                logger.exception("Autonomous trial %d failed", trial)
                reflections.append(f"Erro técnico: {e}. Tentar abordagem diferente.")
                last_response = f"Erro: {e}"

        # Após max_trials, verifica confiança para HITL
        if self.hitl_enabled:
            # Se ainda falhou, pede humano
            hitl_id = await self._create_hitl(conversation_id, user_message, last_response, db, reason="Falha após 3 tentativas autônomas")
            return f"⏸️ [HITL] Não consegui resolver autonomamente após {self.max_trials} tentativas. Reflexões: {' | '.join(reflections[-2:])}. Aguardando humano (ID: {hitl_id}). Última tentativa: {last_response[:500]}"

        return last_response or "Não consegui resolver. Tente reformular."

    async def run_stream(
        self, conversation_id: str, user_message: str, db=None
    ):
        """Stream an autonomous run, including trial boundaries.

        The trial loop in :meth:`run` is a coroutine, so it cannot itself be
        iterated. Fan-in via a queue: ``run`` pushes events into the queue as
        it produces them, and this generator yields whatever arrives until the
        run finishes.

        Note each trial calls the inner runtime, which fires AGENT_START and
        AGENT_END per attempt. Subscribers must treat node lifecycle as an
        idempotent state set, not a counter.
        """
        import asyncio as _asyncio

        q: "_asyncio.Queue[dict]" = _asyncio.Queue()

        async def _emit(ev: dict) -> None:
            await q.put(ev)

        task = _asyncio.create_task(
            self.run(conversation_id, user_message, db, emit=_emit)
        )
        try:
            while True:
                getter = _asyncio.create_task(q.get())
                done, _ = await _asyncio.wait(
                    {getter, task}, return_when=_asyncio.FIRST_COMPLETED
                )
                if getter in done:
                    yield getter.result()
                else:
                    getter.cancel()
                    break
            # Drain anything queued between the run finishing and this check.
            while not q.empty():
                yield q.get_nowait()
            # Authoritative final text for stream consumers (Telegram
            # streaming): tokens alone cannot express HITL/screened
            # outcomes or DB-fallback responses with no token events.
            if task.done() and not task.cancelled() and task.exception() is None:
                yield {"type": "autonomous_done", "result": task.result() or ""}
        finally:
            if not task.done():
                task.cancel()
            try:
                await task
            except (_asyncio.CancelledError, Exception):
                pass

    async def _append_trace(self, db, conversation_id: str, entry: dict) -> None:
        """Append one final trial entry to the conversation timeline."""
        if not db or not conversation_id:
            return
        try:
            from aios.db.backend import db_session
            from aios.db.models import Conversation

            async with db_session() as _db:
                conv = await _db.get(Conversation, conversation_id)
                if conv is None:
                    return
                extra = dict(conv.extra_data or {})
                trace = list(extra.get("autonomous_trace", []))
                trace.append(entry)
                extra["autonomous_trace"] = trace[-5:]
                conv.extra_data = extra
                await _db.commit()
        except Exception:
            logger.warning("autonomous trace write failed", exc_info=True)

    def _needs_hitl(self, response: str, user_message: str) -> bool:
        """Heurística HITL: só quando realmente não pode resolver ou exige aprovação humana.
        - Valor alto (≥R$5k + deal) → precisa aprovação
        - Desconto >X% → precisa aprovação (ex: 10%)
        - Delete/drop → precisa aprovação
        - Fora disso, autônomo resolve sozinho
        """
        # Callers must pass the ORIGINAL customer message, never injected
        # scaffolding (skill bodies, menu/ICM context): skill text mentions
        # thresholds like "R$5k"/"deal"/"proposta" and false-triggered HITL
        # on the very first sales turn (2026-12-11). Money/discount scans
        # below run on the RESPONSE only — the approval-requiring act is
        # the agent's own quote/offer, not the customer stating a budget
        # or asking a question. Deal/proposta context may come from either.
        resp = (response or "").lower()
        text = resp + " " + (user_message or "").lower()
        import re
        # 1. Valor alto (≥R$5k + deal/proposta) → HITL
        for m in re.finditer(r"r\$\s*([\d.,]+)\s*(k)?|(\d+)\s*reais|\b(\d+)k\b", resp):
            val_str = m.group(1) or m.group(3) or m.group(4)
            if not val_str:
                continue
            try:
                is_k = bool(m.group(2) or m.group(4))
                val_clean = val_str.replace(".", "").replace(",", ".")
                if "." in val_str and "," not in val_str and len(val_str.split(".")[-1]) == 3:
                    val_clean = val_str.replace(".", "")
                val = float(val_clean)
                if is_k:
                    val *= 1000
                if val >= self.hitl_value_threshold:
                    if "crm_update" in text or "deal" in text or "proposta" in text:
                        return True
            except Exception:
                continue
        if re.search(r"\b[5-9]\s*k\b|\b\d{2,}\s*k\b", resp):
            if "crm_update" in text or "deal" in text or "proposta" in text:
                return True
        # 2. Desconto >X% → HITL (ex: 15% desconto) — agent's own offer only
        for m in re.finditer(r"(\d+)\s*%\s*(desconto|off|discount)", resp):
            try:
                pct = int(m.group(1))
                if pct >= self.hitl_discount_threshold:
                    return True
            except Exception:
                continue
        if "desconto" in resp and any(f"{p}%" in resp for p in range(self.hitl_discount_threshold, 100)):
            return True
        # 3. Delete / drop → HITL
        #
        # Only when the user ASKS for the destructive action. The old check
        # scanned `response + user_message`, so ordinary phrasing ("remove the
        # duplicate lead", "apaga o contato antigo") matched and the agent
        # replied "⏸️ [HITL]" instead of doing the job, on the first try, every
        # time. Scan the user's own request and require the verb, not the nouns
        # that sit next to it.
        if re.search(
            r"\b(?:delet\w+|dro\w+|apag\w+|remov\w+|exclu\w+|elimin\w+)\b",
            (user_message or "").lower(),
        ):
            return True
        return False

    async def _create_hitl(self, conversation_id: str, user_message: str, response: str, db, reason: str = "Valor > threshold") -> str:
        """Cria PendingAction para humano aprovar."""
        try:
            import uuid
            action_id = str(uuid.uuid4())
            # request_approval BLOCKS until a human decides (or the 300s timeout
            # expires). It was awaited here on the hot path of every HITL reply,
            # so creating the approval parked the agent run for five minutes.
            # Return the id immediately; the detached waiter resumes once on
            # approval, reject/timeout leave the run parked.
            import asyncio as _aio

            _aio.create_task(self._await_hitl_decision(
                action_id, conversation_id, user_message, response, reason
            ))
            return action_id
        except Exception as e:
            logger.warning("HITL creation failed: %s", e)
            return "falha ao criar aprovação"

    async def _await_hitl_decision(
        self, action_id: str, conversation_id: str,
        user_message: str, response: str, reason: str,
    ) -> None:
        """Wait for the verdict; resume once only on a real approval.

        Side effects stay behind AgentRuntime's own pre-execution HITL gate.
        This handler never replays tools or treats reject/timeout as consent.
        """
        try:
            from aios.core.approval import approval_manager

            ok = await approval_manager.request_approval(
                action_id=action_id,
                agent_id=self.agent.id,
                org_id=self.agent.org_id,
                conversation_id=conversation_id,
                tool_name="autonomous_hitl",
                tool_args={
                    "user_message": user_message,
                    "response": response[:500],
                    "reason": reason,
                },
                context_summary=f"HITL: {reason}",
            )
            logger.info("HITL %s decided: approved=%s", action_id, ok)
        except Exception:
            logger.exception("HITL %s could not be recorded", action_id)
            return
        if not ok:
            return
        if not self.agent.org_id:
            logger.warning("HITL %s approved without org — no resume", action_id)
            return
        try:
            from aios.db.backend import db_session
            from aios.db.models import Conversation

            async with db_session() as db:
                conv = await db.get(Conversation, conversation_id, with_for_update=True)
                if conv is None or conv.org_id != self.agent.org_id:
                    logger.warning("HITL %s org/conversation mismatch — no resume", action_id)
                    return
                # A verdict alone is not consent: require the persisted row
                # approved by this agent's org before any runtime resume.
                from aios.db.models import PendingAction as PendingActionModel

                row = await db.get(PendingActionModel, action_id)
                if (
                    row is None
                    or row.org_id != self.agent.org_id
                    or row.status != "approved"
                    or not row.decided_by
                ):
                    logger.warning("HITL %s has no valid approved row — no resume", action_id)
                    return
                marker = {
                    "action_id": action_id,
                    "tool_name": row.tool_name,
                    "tool_args": row.tool_args,
                }
                extra = dict(conv.extra_data or {})
                prior = extra.get(_HITL_RESUME_KEY)
                claimed = list(prior) if isinstance(prior, list) else []
                if action_id in claimed:
                    return
                extra[_HITL_RESUME_KEY] = [*claimed[-9:], action_id]
                conv.extra_data = extra
                await db.commit()
                # One bounded runtime pass. No autonomous loop, no tool replay
                # here: AgentRuntime's pre-execution gate replays the marker.
                await self.runtime.run(
                    conversation_id, user_message, db, approved_hitl=marker
                )
                logger.info("HITL %s resumed once", action_id)
        except Exception:
            logger.exception("HITL %s could not resume", action_id)

    async def _extract_skill(self, user_message: str, trajectory: List[dict], reflections: List[str], db):
        """Extrai skill de trajetória de sucesso (ELL)."""
        try:
            from aios.core.skills import skill_store
            # Só extrai se teve reflexão e sucesso no retry
            if len(reflections) < 1:
                return
            skill_name = f"auto:{user_message[:30].lower().replace(' ', '_')}"
            skill_content = f"Task: {user_message}\nReflections: {' | '.join(reflections)}\nSuccess trajectory: {json.dumps(trajectory[-2:], ensure_ascii=False)[:1000]}"
            await skill_store.create(
                agent_id=self.agent.id,
                org_id=self.agent.org_id,
                name=skill_name,
                description=f"Auto-extraída de sucesso após {len(reflections)} reflexões",
                skill_type="auto_learned",
                content=skill_content,
                source_conversation_id=trajectory[0].get("conversation_id") if trajectory else None,
            )
            logger.info("Skill auto-extraída: %s", skill_name)
        except Exception as e:
            logger.debug("Skill extraction failed: %s", e)

    async def _consolidate_memory(
        self, conversation_id: str, reflections: List[str], db, user_message: str = ""
    ):
        """Consolidação dual-buffer (U-Mem style): hot -> long_term após validação."""
        if not reflections:
            return
        reflection_text = " | ".join(reflections[-2:])
        try:
            # Injeta reflexão no memory como episodic
            await self.runtime.memory.add(conversation_id, "system", f"[Reflexão aprendida] {reflection_text}")
        except Exception:
            pass
        try:
            from aios.core.second_brain import consolidate_reflection
            await consolidate_reflection(self.agent.id, self.agent.org_id or "", conversation_id, reflections)
        except Exception:
            pass
        try:
            from aios.core.agent_db import agent_db

            await agent_db.create_reflection(
                agent_id=self.agent.id,
                org_id=self.agent.org_id or "",
                conversation_id=conversation_id,
                task_summary=(user_message or "")[:500],
                what_went_well="",
                what_could_improve=reflection_text,
                key_insight=reflection_text,
                action_items=[],
                score=0.0,
                tokens_used=0,
                extra_data={
                    "source": "autonomous_reflection",
                    "conversation_id": conversation_id,
                },
            )
        except Exception:
            pass
