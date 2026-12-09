"""Intent-based tool subsetting — offer fewer tool schemas per run.

Tool schemas are resent on every LLM call (~3k tokens for 18 tools), so
offering the whole union when the run clearly needs one capability area
wastes input tokens. Classification is keyword-based over the user
message; when intent is absent or ambiguous the caller falls back to
ALL tools (safe default). Opt-in per agent via
`governance_config["tool_intent_filter"]` — the runtime never filters
unless the agent opted in.
"""

# Always offered: cheap, cross-cutting, or needed to recover (read_skill
# lets the model pull a playbook it was not offered schemas for).
CORE_TOOLS = {
    "calculator",
    "current_datetime",
    "read_skill",
    "load_project_skills",
    "notify_human",
}

# group -> (tool name prefixes, explicit tool names, keywords PT/EN)
GROUPS: dict[str, tuple[tuple[str, ...], frozenset[str], tuple[str, ...]]] = {
    "crm": (
        ("crm_", "lead_"),
        frozenset({"hubspot", "pipedrive", "rdstation", "cal_booking"}),
        ("crm", "lead", "deal", "pipeline", "negócio", "negocio", "proposta",
         "venda", "vendas", "orçamento comercial", "cadastro de cliente"),
    ),
    "comms": (
        ("send_", "whatsapp_", "voice_"),
        frozenset({"transcribe", "proactive_alerts", "ask_team_manager"}),
        ("whatsapp", "mensagem", "e-mail", "email", "ligação", "ligacao",
         "voz", "áudio", "audio", "transcrev", "template", "recado"),
    ),
    "webdata": (
        ("web_", "http_", "sql_", "etl_", "rag_"),
        frozenset({"read_file", "code", "python_sandbox", "transform",
                   "if_branch", "wait"}),
        ("busque", "busca", "pesquis", "search", "site", "planilha", "dados",
         "sql", "consulta", "relatório", "relatorio", "analis", "resumo"),
    ),
    "dev": (
        ("sql_",),
        frozenset({"request_build", "code", "python_sandbox", "http_request",
                   "http_get", "read_file"}),
        ("código", "codigo", "code", "bug", "deploy", "build", "script",
         "função", "funcao", "sistema fora", "erro no sistema"),
    ),
}


def _tool_in_group(name: str, prefixes: tuple[str, ...], explicit: frozenset[str]) -> bool:
    return name in explicit or name.startswith(prefixes)


def classify_tool_intent(text: str, tool_names: set[str]) -> set[str] | None:
    """Return the tool-name subset to offer for this message, or None = offer all.

    None when no group matches, several groups match (ambiguous), or the
    subset would barely shrink the schema payload anyway.
    """
    if not text or not tool_names:
        return None
    lowered = text.lower()
    matched = [
        group
        for group, (_pre, _exp, keywords) in GROUPS.items()
        if any(kw in lowered for kw in keywords)
    ]
    if len(matched) != 1:
        return None
    prefixes, explicit, _kw = GROUPS[matched[0]]
    allowed = {n for n in tool_names if n in CORE_TOOLS or _tool_in_group(n, prefixes, explicit)}
    if len(allowed) >= int(len(tool_names) * 0.8):
        return None
    return allowed
