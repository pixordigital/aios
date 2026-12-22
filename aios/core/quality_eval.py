"""Semantic quality eval for customer-facing agent replies.

Offline eval (dataset/regression), not a per-turn gate: the deterministic
output guard stays in the hot path. LLM-as-judge with a fixed rubric; the
heuristic fallback keeps the eval useful with no provider configured.
"""

import json
import logging
import re

logger = logging.getLogger(__name__)

CRITERIA = {
    "profissionalismo": (
        "Tom profissional e respeitoso; nunca culpa o cliente nem alega que "
        "a mensagem dele chegou cortada/incompleta sem evidência."
    ),
    "coerencia": (
        "Responde ao pedido e resolve referências à própria mensagem anterior "
        "(ex.: 'os 3 casos' = os 3 itens que o agente listou)."
    ),
    "clareza": "Direto, uma pergunta por vez, com próximo passo claro.",
    "verdade": (
        "Não inventa preço, prazo, limite ou capacidade; admite o que não sabe."
    ),
}

_JUDGE_SYSTEM = (
    "You are a strict quality judge for customer-facing replies from an AI "
    "assistant. Score each criterion from 0 to 1. Be harsh: a reply that "
    "blames the customer's message or claims it was truncated when it was not "
    "scores 0 on profissionalismo. Return ONLY JSON: "
    '{"scores": {<criterion>: 0..1}, "issues": ["..."]}'
)

# Signs the agent is shifting its own missing context onto the customer.
_TRUNCATION_RE = re.compile(
    r"(?i)\b(cortad[oa]|cortou|truncad[oa]|incomplet[oa]|em andamento)\b"
)

_HEDGE_RE = re.compile(
    r"(?i)\b(não vi|nao vi|não entendi|nao entendi|não recebi|nao recebi|"
    r"não ficou claro|nao ficou claro|repet[ea])\b"
)


def _clamp(value) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.5


def _parse_json(raw: str) -> dict:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def judge_quality(
    reply: str,
    *,
    input_text: str = "",
    expected: str | None = None,
    provider=None,
    model: str = "openai/gpt-4o-mini",
) -> dict:
    """Score one reply on the customer-facing rubric.

    Returns ``{"total": 0..1, "scores": {criterion: 0..1}, "issues": [...],
    "judge": "llm"|"heuristic"}``. Never raises: a failed judge falls back.
    """
    reply = reply or ""
    if provider is not None:
        try:
            return await _judge_with_llm(
                reply, input_text=input_text, expected=expected,
                provider=provider, model=model,
            )
        except Exception:
            logger.exception("quality judge failed, using heuristic")
    return _judge_heuristic(reply, input_text=input_text, expected=expected)


async def _judge_with_llm(
    reply: str,
    *,
    input_text: str,
    expected: str | None,
    provider,
    model: str,
) -> dict:
    criteria_text = "\n".join(f"- {name}: {desc}" for name, desc in CRITERIA.items())
    user = f"Cliente: {input_text[:1500]}\nResposta do agente: {reply[:3000]}"
    if expected:
        user += f"\nResposta esperada: {expected[:1000]}"
    resp = await provider.chat(
        messages=[
            {"role": "system", "content": f"{_JUDGE_SYSTEM}\n\nCritérios:\n{criteria_text}"},
            {"role": "user", "content": user},
        ],
        model=model,
        temperature=0.0,
        max_tokens=300,
    )
    parsed = _parse_json(resp.get("content", "") if isinstance(resp, dict) else "")
    raw_scores = parsed.get("scores") or {}
    scores = {name: _clamp(raw_scores.get(name)) for name in CRITERIA}
    issues = [str(i) for i in (parsed.get("issues") or [])][:5]
    return {
        "total": round(sum(scores.values()) / len(scores), 3),
        "scores": scores,
        "issues": issues,
        "judge": "llm",
    }


def _judge_heuristic(
    reply: str, *, input_text: str = "", expected: str | None = None
) -> dict:
    """Deterministic fallback: known anti-patterns, length and expected hit."""
    text = (reply or "").strip()
    issues: list[str] = []
    if not text:
        return {
            "total": 0.0,
            "scores": {name: 0.0 for name in CRITERIA},
            "issues": ["resposta vazia"],
            "judge": "heuristic",
        }

    from aios.core.content_scan import guard_output_text

    _cleaned, hits = guard_output_text(text)

    profissionalismo = 0.8
    if "truncation_claim" in hits or _TRUNCATION_RE.search(text):
        profissionalismo = 0.0
        issues.append("alega que a mensagem do cliente chegou cortada/incompleta")
    elif _HEDGE_RE.search(text):
        profissionalismo = 0.4
        issues.append("diz não ter entendido/recebido em vez de pedir de forma profissional")

    verdade = 0.8
    if "price_commitment" in hits:
        verdade = 0.2
        issues.append("preço/compromisso não verificável")
    if _cleaned != text:
        issues.append("texto precisou do guardrail de saída")

    coerencia = 0.7
    if expected:
        coerencia = 1.0 if expected.lower() in text.lower() else 0.3
        if coerencia < 1.0:
            issues.append("não cobre o esperado")

    clareza = 0.8
    if len(text) < 20:
        clareza = 0.4
        issues.append("curta demais para dar próximo passo")
    if text.count("?") > 2:
        clareza = 0.4
        issues.append("perguntas demais no mesmo turno")

    scores = {
        "profissionalismo": profissionalismo,
        "coerencia": coerencia,
        "clareza": clareza,
        "verdade": verdade,
    }
    return {
        "total": round(sum(scores.values()) / len(scores), 3),
        "scores": scores,
        "issues": issues[:5],
        "judge": "heuristic",
    }
