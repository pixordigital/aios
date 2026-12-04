"""Tenant-scoped revenue event rules (Batch 5.2).

Rules live in the `event_rules` table (see alembic e5f7a8b9c0d1). One rule per
(org, event_type pattern, department) is enough for the lead-lifecycle slice:
trigger = dotted event type, condition = JSON guard, department, template,
priority, dedupe_window_seconds, policy (dispatch|ignore).

Deterministic evaluation only; no LLM authority here.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

POLICY_DISPATCH = "dispatch"
POLICY_IGNORE = "ignore"
KNOWN_POLICIES = (POLICY_DISPATCH, POLICY_IGNORE)

_RULE_DEDUPE: dict[tuple[str, str, str], float] = {}


@dataclass(frozen=True)
class EventRule:
    id: str
    org_id: str
    event_type: str
    department: str | None = None
    policy: str = POLICY_DISPATCH
    condition: Mapping[str, Any] = field(default_factory=dict)
    priority: int = 0
    dedupe_window_seconds: int | None = None
    enabled: bool = True

    @classmethod
    def from_row(cls, row: Any) -> "EventRule":
        def _s(v: Any) -> str | None:
            if v is None:
                return None
            text = str(v).strip()
            return text or None

        def _d(v: Any) -> dict:
            if isinstance(v, dict):
                return dict(v)
            if isinstance(v, str) and v.strip():
                import json

                try:
                    parsed = json.loads(v)
                    return dict(parsed) if isinstance(parsed, dict) else {}
                except Exception:
                    return {}
            return {}

        return cls(
            id=str(getattr(row, "id", "") or ""),
            org_id=str(getattr(row, "org_id", "") or ""),
            event_type=str(getattr(row, "event_type", "") or ""),
            department=_s(getattr(row, "department", None)),
            policy=str(getattr(row, "policy", "") or POLICY_DISPATCH),
            condition=_d(getattr(row, "condition", None)),
            priority=int(getattr(row, "priority", 0) or 0),
            dedupe_window_seconds=getattr(row, "dedupe_window_seconds", None) and int(getattr(row, "dedupe_window_seconds")),
            enabled=bool(getattr(row, "enabled", True)),
        )


def _matches(pattern: str, event_type: str) -> bool:
    p = str(pattern or "").strip()
    e = str(event_type or "").strip()
    if not p or not e:
        return False
    if p == e:
        return True
    if p.endswith("*") and e.startswith(p[:-1]):
        return True
    return False


def active_rules(*, org_id: str, event_type: str, rows: Iterable[Any]) -> list[EventRule]:
    """Tenant-scoped, enabled rules for one (org, event_type), highest priority first."""
    out: list[EventRule] = []
    for row in rows or []:
        rule = EventRule.from_row(row)
        if rule.org_id != str(org_id):
            continue
        if not _matches(rule.event_type, event_type):
            continue
        if not rule.enabled or rule.policy not in KNOWN_POLICIES:
            continue
        out.append(rule)
    return sorted(out, key=lambda r: -r.priority)


def evaluate_condition(condition: Mapping[str, Any], payload: Mapping[str, Any]) -> bool:
    """Deterministic condition guard. Empty condition allows. min_value is the only
    supported numeric guard for the lead slice (e.g. minimum deal value to act on)."""
    cond = dict(condition or {})
    if not cond:
        return True
    min_value = cond.get("min_value")
    if isinstance(min_value, (int, float)) and not isinstance(min_value, bool):
        try:
            value = float((payload or {}).get("value") or 0)
        except Exception:
            return True
        return value >= float(min_value)
    return True


def check_dedupe(*, org_id: str, event_type: str, idempotency_key: str, window_seconds: int | None) -> bool:
    """Dedupe window for the same (org, event, fact). Bounded; default no window."""
    window = float(window_seconds) if window_seconds else 0.0
    if window <= 0:
        return True
    key = (str(org_id), str(event_type), str(idempotency_key or ""))
    now = time.monotonic()
    last = _RULE_DEDUPE.get(key)
    if last is not None and (now - last) < window:
        return False
    _RULE_DEDUPE[key] = now
    return True


def reset_event_rules_dedupe() -> None:
    """Test/helper reset."""
    _RULE_DEDUPE.clear()


def should_dispatch(*, event: Any, rules: list[EventRule]) -> bool:
    """Tenant event gate. First enabled rule targeting the event decides;
    no rules -> dispatch (default open, pre-B5 behaviour)."""
    event_type = str(getattr(event, "event_type", "") or "")
    org_id = str(getattr(event, "org_id", "") or "")
    idempotency_key = str(getattr(event, "idempotency_key", "") or "")
    payload = dict(getattr(event, "payload", None) or {})
    for rule in sorted(rules or [], key=lambda r: -r.priority):
        if rule.policy == POLICY_IGNORE:
            return False
        if not evaluate_condition(rule.condition, payload):
            # Dispatch policy requires the condition; not met -> no dispatch.
            return False
        if not check_dedupe(
            org_id=org_id,
            event_type=event_type,
            idempotency_key=idempotency_key,
            window_seconds=rule.dedupe_window_seconds,
        ):
            return False
        return True
    return True


__all__ = [
    "KNOWN_POLICIES",
    "POLICY_DISPATCH",
    "POLICY_IGNORE",
    "EventRule",
    "active_rules",
    "check_dedupe",
    "evaluate_condition",
    "reset_event_rules_dedupe",
    "should_dispatch",
]
