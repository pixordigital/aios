"""Sales Coach core: call-transcript analysis + objection simulation drills.

Inspired by the Viver de IA sales machine (docs/REA_VIVERDEIA_2026_12_13.md):
recorded calls become coaching, seller errors become morning simulations,
score ≥ 8 releases the seller to real calls. AIOS version: paste a transcript
(or pick a Meet session once STT is on) → structured analysis; drill vs AI
prospect by objection type → graded feedback.

All LLM access goes through `_llm_chat` (test seam). Scores are coaching
signals, never certified metrics.
"""

import json
import logging
import re

logger = logging.getLogger(__name__)

MODEL = "openai/gpt-4o-mini"
PASS_SCORE = 8.0


def coach_enabled_for(org) -> bool:
    """Org toggle (extra_data.sales_coach_enabled, default on)."""
    if org is None:
        return True
    extra = org.extra_data if isinstance(getattr(org, "extra_data", None), dict) else {}
    return str(extra.get("sales_coach_enabled", "1")) != "0"


async def _llm_chat(messages: list[dict], max_tokens: int = 1500) -> str:
    from aios.core.providers import OpenRouterProvider

    msg = await OpenRouterProvider().chat(
        messages, model=MODEL, temperature=0.3, max_tokens=max_tokens
    )
    return (msg.get("content") or "").strip()


def parse_json_object(text: str) -> dict:
    """First JSON object in text (LLMs wrap JSON in fences/prose). {} on failure."""
    if not text:
        return {}
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, _end = decoder.raw_decode(text[m.start():])
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return {}


def _clamp_score(value) -> float | None:
    try:
        score = float(value)
    except Exception:
        return None
    return max(0.0, min(10.0, score))


def _str_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()][:20]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


ANALYZE_SYSTEM = """Você é um coach de vendas sênior analisando uma transcrição de call comercial em português.
Avalie com rigor e evidência (cite trechos curtos quando útil). Responda SOMENTE JSON válido, sem markdown, neste formato exato:
{"score_geral": 7.5, "scores": {"abertura": 0-10, "qualificacao": 0-10, "objecoes": 0-10, "fechamento": 0-10, "proximos_passos": 0-10}, "objecoes_detectadas": [{"tipo": "preço|timing|concorrente|pensar|autoridade|outra", "trecho": "citação curta", "como_tratou": "bom|fraco", "melhoria": "o que fazer diferente"}], "acertos": ["..."], "erros": ["..."], "proximos_passos": ["ação concreta com dono/prazo quando inferível"]}
Notas são números de 0 a 10 (um decimal). Seja direto: vendedor mediano fica entre 5 e 7."""


async def analyze_transcript(transcript: str, title: str = "") -> dict:
    raw = await _llm_chat([
        {"role": "system", "content": ANALYZE_SYSTEM},
        {"role": "user", "content": f"Título: {title or 'Call comercial'}\n\nTranscrição:\n{transcript[:24000]}"},
    ])
    data = parse_json_object(raw)
    scores_raw = data.get("scores") if isinstance(data.get("scores"), dict) else {}
    scores = {k: _clamp_score(scores_raw.get(k)) for k in
              ("abertura", "qualificacao", "objecoes", "fechamento", "proximos_passos")}
    objections = []
    for item in data.get("objecoes_detectadas") or []:
        if isinstance(item, dict):
            objections.append({
                "tipo": str(item.get("tipo") or "outra")[:40],
                "trecho": str(item.get("trecho") or "")[:300],
                "como_tratou": str(item.get("como_tratou") or "")[:20],
                "melhoria": str(item.get("melhoria") or "")[:400],
            })
    return {
        "score_geral": _clamp_score(data.get("score_geral")),
        "scores": scores,
        "objecoes_detectadas": objections[:20],
        "acertos": _str_list(data.get("acertos")),
        "erros": _str_list(data.get("erros")),
        "proximos_passos": _str_list(data.get("proximos_passos")),
        "raw": "" if data else raw[:4000],
    }


PERSONAS = {
    "preco": ("Marcos", "diretor financeiro cauteloso, direto, questiona custo/ROI"),
    "timing": ("Luciana", "gerente de operações sobrecarregada, sem tempo agora"),
    "concorrente": ("Rafael", "já usa um concorrente e está satisfeito"),
    "pensar": ("Fernanda", "sócia que quer pensar e conversar com o sócio"),
    "sem_objecao": ("Paulo", "prospect curioso e receptivo, faz boas perguntas"),
}

OPENERS = {
    "preco": "Olá. Antes de tudo: quanto custa isso? Porque aqui a gente já cortou verba de ferramenta esse ano e eu preciso de número bem claro pra defender internamente.",
    "timing": "Oi, tudo bem? Olha, o momento não é bom — estamos no meio de uma reestruturação e eu mal tenho tempo de apagar incêndio. Se for pra avaliar, tem que ser rápido e sem burocracia.",
    "concorrente": "Olá. A gente já usa uma solução parecida hoje e funciona bem. Pra trocar, você vai ter que me mostrar uma diferença muito clara, senão não faz sentido mexer no que está quieto.",
    "pensar": "Oi! Achei a conversa boa, mas eu preciso dividir essa decisão com meu sócio e pensar com calma. Não costumo fechar nada na primeira reunião, entende?",
    "sem_objecao": "Olá, tudo bem? Vi que vocês trabalham com isso e bateu uma curiosidade real. Me conta mais: como funciona na prática pro meu time?",
}


def drill_persona(objection_type: str) -> tuple[str, str, str]:
    name, desc = PERSONAS.get(objection_type, PERSONAS["preco"])
    return objection_type if objection_type in PERSONAS else "preco", name, desc


def drill_opener(objection_type: str, persona_name: str = "") -> str:
    return OPENERS.get(objection_type, OPENERS["preco"])


def _prospect_system(objection_type: str, persona_name: str) -> str:
    _key, _name, desc = drill_persona(objection_type)
    return (
        f"Você é {persona_name or _name}, {desc}, num papel de prospect numa simulação de treino de vendas "
        "em português. Responda como o prospect responderia: curto (2-4 frases), natural, com a objeção "
        "principal sempre presente. Nunca saia do personagem, nunca mencione que é uma simulação ou IA. "
        "Se o vendedor argumentar muito bem, ceda gradualmente (sem ceder de imediato)."
    )


async def drill_reply(messages: list[dict], objection_type: str, persona_name: str) -> str:
    history = [
        {"role": m.get("role") if m.get("role") in ("user", "assistant") else "user",
         "content": str(m.get("content") or "")[:2000]}
        for m in messages[-20:]
    ]
    return await _llm_chat(
        [{"role": "system", "content": _prospect_system(objection_type, persona_name)}] + history,
        max_tokens=400,
    )


SCORE_SYSTEM = """Você é o coach avaliando uma simulação de vendas (vendedor = usuário, prospect = assistente) em português.
Responda SOMENTE JSON válido: {"nota": 0-10 (um decimal), "pontos_fortes": ["..."], "ajustes": ["ajuste acionável, na ordem de impacto"]}.
Critério: nota >= 8 só com objeção bem conduzida + próximo passo claro; vendedor mediano fica entre 5 e 7. Cite falas quando útil."""


async def score_drill(messages: list[dict], objection_type: str) -> dict:
    transcript = "\n".join(
        f"{'Vendedor' if m.get('role') == 'user' else 'Prospect'}: {m.get('content') or ''}"
        for m in messages
    )
    raw = await _llm_chat([
        {"role": "system", "content": SCORE_SYSTEM},
        {"role": "user", "content": f"Tipo de objeção treinada: {objection_type}\n\n{transcript[:12000]}"},
    ])
    data = parse_json_object(raw)
    score = _clamp_score(data.get("nota"))
    return {
        "nota": score,
        "liberado": bool(score is not None and score >= PASS_SCORE),
        "pontos_fortes": _str_list(data.get("pontos_fortes")),
        "ajustes": _str_list(data.get("ajustes")),
        "raw": "" if data else raw[:2000],
    }


COACH_LIVE_SYSTEM = """Você é coach de vendas EM TEMPO REAL dentro de uma call comercial. O prospect acabou de falar e o vendedor precisa responder agora.
Responda SOMENTE JSON válido: {"objecao": "tipo curto da objeção (ex.: preço, tempo, confiança, concorrente)", "leitura": "o que o prospect realmente quer dizer ou teme (1-2 frases)", "argumentos": ["frase falável 1", "frase falável 2", "frase falável 3"], "pergunta_sugerida": "pergunta curta para avançar a conversa"}
Argumentos são frases prontas para o vendedor FALAR, curtas e naturais em PT-BR, sem jargão. Não invente preços, prazos ou dados que não estão na conversa."""


async def coach_tip(dialogue: list[dict]) -> dict:
    """One realtime tip from recent dialogue ([{speaker, text}])."""
    lines = "\n".join(
        f"{(d.get('speaker') or 'Participante')}: {d.get('text') or ''}" for d in dialogue[-14:]
    )
    raw = await _llm_chat([
        {"role": "system", "content": COACH_LIVE_SYSTEM},
        {"role": "user", "content": f"Conversa recente da call:\n{lines[:6000]}\n\nGere a dica para a última fala do prospect."},
    ], max_tokens=500)
    data = parse_json_object(raw)
    return {
        "objecao": str(data.get("objecao") or "")[:80],
        "leitura": str(data.get("leitura") or "")[:400],
        "argumentos": _str_list(data.get("argumentos"))[:3],
        "pergunta_sugerida": str(data.get("pergunta_sugerida") or "")[:300],
        "raw": "" if data else raw[:1000],
    }
