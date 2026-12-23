"""List WhatsApp conversations whose last inbound message has no reply yet.

A conversation is "unanswered" when its NEWEST message is role='user'
(the contact spoke last). Agent replies are role='assistant', so a
replied conversation drops off the list automatically.
"""

import logging

from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


class ListUnansweredWhatsAppInput(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)


class ListUnansweredWhatsAppTool(BaseTool):
    name = "list_unanswered_whatsapp"
    description = "List WhatsApp conversations where the last inbound message still has no reply"
    input_model = ListUnansweredWhatsAppInput

    async def run(self, limit: int = 20) -> dict:
        org_id = str(getattr(self, "_org_id", "") or "").strip()
        if not org_id:
            return {"ok": False, "error": "Sem org_id"}
        try:
            from sqlalchemy import func, select

            from aios.db.backend import db_session
            from aios.db.models import Conversation, Message

            async with db_session(org_id=org_id) as db:
                latest = (
                    select(
                        Message.conversation_id.label("cid"),
                        func.max(Message.created_at).label("last_ts"),
                    )
                    .join(Conversation, Conversation.id == Message.conversation_id)
                    .where(
                        Conversation.org_id == org_id,
                        Conversation.channel.in_(("evolution", "whatsapp")),
                    )
                    .group_by(Message.conversation_id)
                    .subquery()
                )
                rows = (
                    await db.execute(
                        select(
                            Conversation.external_id,
                            Conversation.channel,
                            Message.content,
                            Message.created_at,
                            Message.extra_data,
                        )
                        .join(
                            latest,
                            (Message.conversation_id == latest.c.cid)
                            & (Message.created_at == latest.c.last_ts),
                        )
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .where(
                            Conversation.org_id == org_id,
                            Conversation.channel.in_(("evolution", "whatsapp")),
                            Message.role == "user",
                        )
                        .order_by(Message.created_at.desc())
                        .limit(int(limit))
                    )
                ).all()
            items = []
            for external_id, channel, content, created_at, extra in rows:
                items.append(
                    {
                        "contact": external_id,
                        "channel": channel,
                        "text": str(content)[:200],
                        "instance": str((extra or {}).get("instance") or ""),
                        "at": created_at.isoformat() if created_at else None,
                    }
                )
            return {"ok": True, "count": len(items), "items": items}
        except Exception:
            logger.exception("list_unanswered_whatsapp failed")
            return {"ok": False, "error": "list_unanswered_whatsapp failed"}


TOOL_REGISTRY["list_unanswered_whatsapp"] = {
    "code_reference": "aios.tools.whatsapp_pending.ListUnansweredWhatsAppTool",
}
