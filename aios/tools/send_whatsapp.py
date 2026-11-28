"""Send WhatsApp text via Evolution API."""

import logging

from pydantic import BaseModel, Field
from sqlalchemy import select

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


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
        org_id = str(getattr(self, "_org_id", "") or "").strip()
        if not org_id:
            return {"ok": False, "error": "Evolution instance ownership cannot be verified without org context"}
        number = str(to).replace("+", "").replace("@s.whatsapp.net", "").strip()
        if not number or not str(text).strip():
            return {"ok": False, "error": "to and text are required"}
        try:
            owned = await _instance_is_owned(org_id, target)
        except Exception:
            logger.exception("send_whatsapp ownership check failed")
            return {"ok": False, "error": "Evolution instance ownership could not be verified"}
        if not owned:
            return {"ok": False, "error": "Evolution instance is not linked to this organization"}
        try:
            result = await evo_send_text(target, number, str(text))
            if result.get("ok"):
                return {"ok": True, "to": number, "instance": target}
            return {"ok": False, "to": number, "instance": target, "error": result.get("error", "send failed")}
        except Exception as e:
            logger.exception("send_whatsapp failed")
            return {"ok": False, "error": str(e)}


TOOL_REGISTRY["send_whatsapp"] = {
    "code_reference": "aios.tools.send_whatsapp.SendWhatsAppTool",
}
