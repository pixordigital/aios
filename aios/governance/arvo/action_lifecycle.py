"""Pure action lifecycle state machine (restored; source original not recoverable).

Statuses match `models.Action`. `transition_action` in `action_service` drives a
subset; this module holds the shared transition table + validators.
"""
from __future__ import annotations

# Statuses observed in peer repo + absorbed models.
ACTION_STATUSES = {
    "PROPOSED",
    "PENDING_APPROVAL",
    "APPROVED",
    "EXECUTING",
    "EXECUTED",
    "VERIFIED",
    "REJECTED",
}

# Transition name → (required_current, resulting_status)
TRANSITIONS: dict[str, tuple[str, str]] = {
    "submit_for_approval": ("PROPOSED", "PENDING_APPROVAL"),
    "approve": ("PENDING_APPROVAL", "APPROVED"),
    "reject": ("PENDING_APPROVAL", "REJECTED"),
    "execute": ("APPROVED", "EXECUTED"),
    "verify": ("EXECUTED", "VERIFIED"),
}


class IllegalTransition(ValueError):
    """Raised when a transition isn't allowed from current status."""


def can_transition(current_status: str, transition: str) -> bool:
    """True if `transition` is legal from `current_status`. Unknown names/statuses → False."""
    if current_status not in ACTION_STATUSES:
        return False
    rule = TRANSITIONS.get(transition)
    return bool(rule and rule[0] == current_status)


def next_status(current_status: str, transition: str) -> str:
    """Return resulting status, or raise `IllegalTransition`."""
    if not can_transition(current_status, transition):
        raise IllegalTransition(f"Cannot {transition!r} from {current_status!r}")
    return TRANSITIONS[transition][1]
