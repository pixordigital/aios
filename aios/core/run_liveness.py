"""Run liveness classification for proactive agent runs.

A run can end without doing anything: empty reply, or a reply that only
announces a plan ("vou fazer…", "next steps:…") with zero tool calls. The
proactive job uses this classification to re-wake the same agent a bounded
number of times instead of publishing a silent no-op as success
(Paperclip heartbeat-liveness pattern, adapted to AIOS signals).
"""

from __future__ import annotations

from aios.core.routine_quiet import is_quiet_result

MAX_LIVENESS_CONTINUATIONS = 2

# First-person future intent + planning nouns, PT/EN/ES. Tight on purpose:
# a false positive costs at most MAX_LIVENESS_CONTINUATIONS extra wakes,
# then an explicit needs-attention event — never an infinite loop.
# shortcut: text heuristics, upgrade to tool/action-event evidence when
# the runtime exposes a durable-progress signal per run.
_PLAN_MARKERS = (
    "vou fazer",
    "vou executar",
    "vou iniciar",
    "vou comecar",
    "vou começar",
    "deixe-me",
    "deixa eu",
    "próximos passos",
    "proximos passos",
    "meu plano",
    "plano de ação",
    "plano de acao",
    "i will start",
    "i will execute",
    "i will now",
    "next steps",
    "my plan",
    "let me start",
    "let me check",
    "voy a hacer",
    "voy a ejecutar",
    "mi plan",
    "próximos pasos",
)


def classify_run_liveness(output: object, tool_calls: object) -> str:
    """Return completed|quiet|empty_response|plan_only for one agent run."""
    text = output if isinstance(output, str) else ""
    if is_quiet_result(text):
        return "quiet"
    if not text.strip():
        return "empty_response"
    try:
        calls = int(tool_calls or 0)
    except (TypeError, ValueError):
        calls = 0
    if calls == 0 and _looks_plan_only(text):
        return "plan_only"
    return "completed"


def _looks_plan_only(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in _PLAN_MARKERS)
