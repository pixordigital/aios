"""Conversation handover state (bot <-> human) shared by API and inbound processing.

State lives in ``Conversation.extra_data["handover"]``:
``{"status": "bot"|"human", "human_id": <id or None>, "at": <iso or None>}``.
"""

from datetime import datetime, timezone

from aios.core.whatsapp_guard import is_handover_return

DEFAULT_HANDOVER = {"status": "bot"}


def get_handover(conv) -> dict:
    extra = getattr(conv, "extra_data", None) or {}
    h = extra.get("handover") if isinstance(extra, dict) else None
    if isinstance(h, dict) and h.get("status") in ("bot", "human"):
        return dict(h)
    return dict(DEFAULT_HANDOVER)


def set_handover(conv, status: str, human_id=None) -> dict:
    if status not in ("human", "bot"):
        raise ValueError(f"invalid handover status: {status}")
    extra = dict(getattr(conv, "extra_data", None) or {})
    h = get_handover(conv)
    h = dict(h)
    h["status"] = status
    if status == "human":
        h["human_id"] = human_id
        h["at"] = datetime.now(timezone.utc).isoformat()
    else:
        h["human_id"] = None
        h["at"] = None
    extra["handover"] = h
    conv.extra_data = extra
    return h


def apply_inbound_handover(conv, *, own_number: str, contact: str, text: str) -> bool:
    """Decide takeover/handoff-back for an inbound WhatsApp message.

    Returns True when the agent must be skipped for this message (human mode
    active). Mutates ``conv.extra_data["handover"]`` when a transition happens.

    - message from the channel's own number (human on phone) while in bot
      mode -> take over: status "human", skip agent.
    - message matching a handoff-back trigger ("volta pro bot"...) while in
      human mode -> handoff back: status "bot", do NOT skip (the agent
      finishes the conversation with this message).
    - status "human" (dashboard take, or above) -> skip agent for any
      message that is not the return trigger.
    """
    is_return = is_handover_return(text or "")
    status = get_handover(conv).get("status", "bot")
    if is_return and status == "human":
        set_handover(conv, "bot")
        status = "bot"
    if status == "human":
        return True
    if not is_return and own_number and (contact or "") == own_number:
        set_handover(conv, "human")
        return True
    return False
