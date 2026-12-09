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
from typing import Any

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


async def review_sensitive_action(
    *,
    org_id: str,
    adapter: str,
    action: str,
    payload: dict[str, Any] | None,
    instructions: str,
    criteria: list[str] | None = None,
    deny_tools: set[str] | None = None,
) -> Verdict:
    """Independent auto-review. Fail closed if verifier unavailable."""
    if f"{adapter}.{action}" in (deny_tools or set()):
        return Verdict(False, "action in org deny list", "deterministic")
    prompt = (
        "You are an independent reviewer of a sensitive business action.\n"
        "Approve only if it follows the run instructions and safety constraints.\n"
        f"Instructions:\n{instructions[:2000]}\n"
        f"Criteria:\n" + "\n".join(f"- {c}" for c in (criteria or [])) + "\n"
        f"Adapter: {adapter}\nAction: {action}\n"
        f"Payload (sanitized): {json.dumps(payload or {}, default=str)[:2000]}\n"
        'Return JSON only: {"pass": true|false, "reason": "<=200 chars"}.'
    )
    try:
        model = TIERS[0]
        provider = get_provider(model)
        resp = await provider.chat_retry(
            messages=[{"role": "user", "content": prompt}],
            model=model,
            temperature=0,
            max_tokens=200,
        )
        content = str(resp.get("content") or "")
        match = _JSON_OBJ.search(content)
        if not match:
            return Verdict(False, "verifier returned no verdict", "judge")
        data = json.loads(match.group(0))
        return Verdict(bool(data.get("pass")), str(data.get("reason") or "")[:500], "judge")
    except Exception as exc:
        logger.warning("sensitive action reviewer unavailable: %s", exc)
        return Verdict(False, f"verifier unavailable: {type(exc).__name__}", "judge")


async def verify_deliverable(mission, task, shared) -> Verdict:
    criteria = criteria_for(mission, task)
    text = deliverable_text(shared)
    verdict = deterministic_verdict(criteria, text)
    return verdict if verdict is not None else await judge(criteria, text)


def _clip(value, limit: int) -> str:
    """One sanitized line fragment; receipts carry no payloads, stay safe anyway."""
    return str(value or "").replace("\r", " ").replace("\n", " ").strip()[:limit]


async def verify_business_run_outcome(
    mission,
    task,
    receipts,
    *,
    criteria: list[str] | None = None,
    extra_evidence: list[str] | None = None,
    external_evidence: list[str] | None = None,
    kpi_evidence: list[str] | None = None,
    external_checks: list | None = None,
    kpi_checks: list | None = None,
    external_world: Any = None,
    **_kwargs,
) -> Verdict:
    """Check run receipts against *declared* criteria.

    `criteria` overrides `criteria_for` (e.g. per-step expected deliverables
    actually declared on the run); `extra_evidence` appends verified evidence
    lines (e.g. agent-step deliverables). Receipts shown are sanitized
    allowlists; no payloads/secrets enter. Scope: verify produced evidence
    against what the run *declares*; cannot query external KPI systems.
    """
    crit = criteria if criteria is not None else criteria_for(mission, task)
    crit = [c for c in (str(x).strip() for x in crit or []) if c]
    if not crit:
        return Verdict(True, "no success criteria declared", "deterministic")

    lines: list[str] = []
    title = _clip(getattr(task, "title", ""), 255)
    if title:
        lines.append(f"Title: {title}")
    for i, receipt in enumerate(receipts or []):
        if not isinstance(receipt, dict):
            continue
        adapter = _clip(receipt.get("adapter"), 120)
        action = _clip(receipt.get("action"), 120)
        status = _clip(receipt.get("status"), 60)
        ok = bool(receipt.get("ok"))
        detail = _clip(receipt.get("detail"), 300)
        lines.append(
            f"step {i} {adapter}.{action}: status={status} ok={ok} {detail}"
        )
    for line in extra_evidence or []:
        text = _clip(line, 500)
        if text:
            lines.append(text)
    for line in external_evidence or []:
        text = _clip(line, 500)
        if text:
            lines.append(f"external: {text}")
    for line in kpi_evidence or []:
        text = _clip(line, 500)
        if text:
            lines.append(f"kpi: {text}")
    # Optional external-world/KPI check callables: each returns evidence string or bool.
    for check in external_checks or []:
        try:
            res = check() if callable(check) else check
            if isinstance(res, str):
                text = _clip(res, 500)
                if text:
                    lines.append(f"external_check: {text}")
            else:
                lines.append(f"external_check: ok={bool(res)}")
        except Exception as exc:
            lines.append(f"external_check: error={type(exc).__name__}")
    for check in kpi_checks or []:
        try:
            res = check() if callable(check) else check
            if isinstance(res, str):
                text = _clip(res, 500)
                if text:
                    lines.append(f"kpi_check: {text}")
            else:
                lines.append(f"kpi_check: ok={bool(res)}")
        except Exception as exc:
            lines.append(f"kpi_check: error={type(exc).__name__}")
    evidence = "\n".join(lines)
    return await judge(crit, evidence)
