"""Deliverable verification gate for mission tasks.

Deterministic checks first; a strict, cheap LLM judge only when the mission
declares prose success criteria. A failed verdict sends the task back with the
reason, up to ATTEMPT_CAP total dispatches, then the orchestrator blocks it.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from aios.core.providers import get_provider
from aios.core.router import TIERS

logger = logging.getLogger(__name__)

ATTEMPT_CAP = 3
_MIN_DELIVERABLE_CHARS = 20
_JSON_OBJ = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str
    source: str  # deterministic | judge


def deliverable_text(shared) -> str:
    last = (shared.inputs or {}).get("ocp_last_run")
    if isinstance(last, str):
        return last
    if isinstance(last, dict):
        for key in ("output", "deliverable", "result", "text", "content"):
            value = last.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def criteria_for(mission, task) -> list[str]:
    raw = [*(mission.success_criteria or []), task.expected_deliverable or ""]
    return [str(c).strip() for c in raw if str(c or "").strip()]


def deterministic_verdict(criteria: list[str], text: str) -> Verdict | None:
    """Decide what code can; None means the declared criteria need a judge."""
    body = (text or "").strip()
    if not body or len(body) < _MIN_DELIVERABLE_CHARS:
        return Verdict(False, "empty or too-short deliverable", "deterministic")
    if body.lower().startswith(("erro:", "error:", "work failed")):
        return Verdict(False, "deliverable is an error report", "deterministic")
    if not criteria:
        return Verdict(True, "no success criteria declared", "deterministic")
    return None


async def judge(criteria: list[str], text: str) -> Verdict:
    """Strict rubric check with the cheapest routable model."""
    model = TIERS[0]
    prompt = (
        "You are a strict deliverable reviewer. Decide only from the evidence.\n"
        "Success criteria:\n"
        + "\n".join(f"- {c}" for c in criteria)
        + "\n\nDeliverable:\n"
        + text[:4000]
        + '\n\nReturn JSON only: {"pass": true|false, "reason": "<=200 chars"}. '
        "pass=true only if the deliverable satisfies EVERY criterion with evidence. "
        "Do not give credit for promises, plans or restatements of the criteria."
    )
    try:
        provider = get_provider(model)
        resp = await provider.chat_retry(
            messages=[{"role": "user", "content": prompt}],
            model=model,
            temperature=0,
            max_tokens=300,
        )
        content = str(resp.get("content") or "")
        match = _JSON_OBJ.search(content)
        if not match:
            return Verdict(False, "verifier returned no verdict", "judge")
        data = json.loads(match.group(0))
        return Verdict(
            bool(data.get("pass")), str(data.get("reason") or "")[:500], "judge"
        )
    except Exception as exc:
        logger.warning("deliverable judge unavailable: %s", exc)
        return Verdict(False, f"verifier unavailable: {type(exc).__name__}", "judge")


async def verify_deliverable(mission, task, shared) -> Verdict:
    criteria = criteria_for(mission, task)
    text = deliverable_text(shared)
    verdict = deterministic_verdict(criteria, text)
    return verdict if verdict is not None else await judge(criteria, text)
