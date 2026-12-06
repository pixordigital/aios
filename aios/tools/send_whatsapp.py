"""Send WhatsApp text via Evolution API."""

import logging
import re
from urllib.parse import quote

from pydantic import BaseModel, Field
from sqlalchemy import select

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

# Same digits-only rule as the wizard (aios/dashboard/app.py:4650).
_NUMBER_RE = re.compile(r"^\d{10,15}$")
# Instance names become one URL path segment; no dots/separators/encoding tricks.
_INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


async def _instance_is_owned(org_id: str, instance: str) -> bool:
    """True only for an active Evolution/WhatsApp connection in this org."""
    from aios.db.backend import db_session
    from aios.db.models import ChannelConnection

    async with db_session(org_id=org_id) as db:
        rows = (
            await db.execute(
                select(ChannelConnection.config).where(
                    ChannelConnection.org_id == org_id,
                    ChannelConnection.channel_type.in_(("evolution", "whatsapp")),
                    ChannelConnection.is_active.is_(True),
                )
            )
        ).all()
    return any(
        str((cfg or {}).get("instance") or (cfg or {}).get("name") or "") == instance
        for (cfg,) in rows
    )


class SendWhatsAppInput(BaseModel):
    to: str = Field(description="WhatsApp number with country code, e.g. 15551234567")
    text: str = Field(description="Message text")
    instance: str = Field(default="", description="Evolution instance name; optional if channel provides it")


class SendWhatsAppTool(BaseTool):
    name = "send_whatsapp"
    description = "Send a WhatsApp text message through the configured Evolution instance"
    input_model = SendWhatsAppInput

    async def run(self, to: str, text: str, instance: str = "") -> dict:
        from aios.core.evolution_api import evo_send_text

        target = str(instance or getattr(self, "_instance", "") or "").strip()
        if not target:
            return {"ok": False, "error": "Evolution instance is required"}
        if not _INSTANCE_RE.fullmatch(target):
            return {"ok": False, "error": "Invalid Evolution instance name"}
        org_id = str(getattr(self, "_org_id", "") or "").strip()
        if not org_id:
            return {"ok": False, "error": "Evolution instance ownership cannot be verified without org context"}
        number = str(to).strip().removesuffix("@s.whatsapp.net").removeprefix("+").strip()
        body = str(text).strip()
        if not _NUMBER_RE.fullmatch(number) or not body:
            return {"ok": False, "error": "to must be 10-15 digits and text is required"}
        try:
            owned = await _instance_is_owned(org_id, target)
        except Exception:
            logger.exception("send_whatsapp ownership check failed")
            return {"ok": False, "error": "Evolution instance ownership could not be verified"}
        if not owned:
            return {"ok": False, "error": "Evolution instance is not linked to this organization"}
        # Same outbound safety path as aios/channels/evolution.py. Fail closed:
        # dropping a message is recoverable, sending past a guard failure is not.
        try:
            from aios.core.whatsapp.anti_ban.signals import is_quarantined
            from aios.core.whatsapp_guard import guard_send, record_ban_signal_shared

            allowed, reason = await guard_send(number, body, provider="evolution", instance=target)
            if not allowed:
                if "global" in reason or "warmup" in reason:
                    await record_ban_signal_shared(number, 30)
                return {"ok": False, "error": f"WhatsApp send blocked: {reason}"}
            if await is_quarantined(org_id, target):
                return {"ok": False, "error": "Evolution instance is quarantined"}
        except Exception:
            logger.exception("send_whatsapp guard failed")
            return {"ok": False, "error": "WhatsApp send guard could not be verified"}
        try:
            result = await evo_send_text(quote(target, safe=""), number, body)
            if result.get("ok"):
                return {"ok": True, "to": number, "instance": target}
            return {"ok": False, "to": number, "instance": target, "error": result.get("error", "send failed")}
        except Exception:
            logger.exception("send_whatsapp failed")
            return {"ok": False, "error": "send failed"}


TOOL_REGISTRY["send_whatsapp"] = {
    "code_reference": "aios.tools.send_whatsapp.SendWhatsAppTool",
}
