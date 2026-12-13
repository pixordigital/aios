"""Instant/scheduled AIOS Meet links for agents (secretary path).

calendar_create_event already auto-links when a guest attendee exists; this
tool covers the no-guest case: instant link (no event) or link attached to an
existing event (writes meeting_url + links the MeetingSession).
"""

import logging

from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.calendar import _db_session, _org_of
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


class MeetCreateLinkInput(BaseModel):
    title: str = Field(default="", description="Título da reunião (instantânea ou fallback)")
    event_id: str = Field(default="", description="ID de evento existente para anexar o link (opcional)")
    provider: str = Field(default="aios_meet", description="aios_meet|google_meet|zoom (padrão: aios_meet)")


class MeetCreateLinkTool(BaseTool):
    name = "meet_create_link"
    description = (
        "Cria link AIOS Meet (LiveKit próprio). Sem event_id: link instantâneo para compartilhar já. "
        "Com event_id: anexa o link ao evento (meeting_url) — use para reunião agendada sem convidado."
    )
    input_model = MeetCreateLinkInput

    async def run(self, title: str = "", event_id: str = "", provider: str = "aios_meet", **kwargs) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org não resolvida para o agente"}
        try:
            from aios.core import meet as meet_core
            from aios.core.schedule_service import get_event

            async with _db_session() as db:
                ev_title = title
                end_at = None
                if event_id:
                    ev = await get_event(db, org_id, event_id)
                    if ev is None:
                        return {"ok": False, "error": "evento não encontrado"}
                    ev_title = ev_title or (ev.title or "")
                    end_at = ev.end_at
                url, room, provider = await meet_core.create_link_for_event(
                    db, str(org_id), title=ev_title, event_id=event_id or None, end_at=end_at,
                    provider=provider,
                )
                if provider == "pixor_only":
                    return {"ok": False, "error": "Apenas a organização Pixor cria links de reunião. Para uma videochamada com o dono da Pixor, use request_owner_time (reunião via assistente).", "provider": provider}
                if not url:
                    return {"ok": False, "error": "AIOS Meet não configurado ou limite do plano atingido", "provider": provider}
                await db.commit()
            return {"ok": True, "link": url, "room": room, "event_id": event_id, "provider": provider}
        except Exception as e:
            logger.warning("meet_create_link falhou org=%s event_id=%s", org_id, event_id, exc_info=True)
            return {"ok": False, "error": str(e)[:300]}


TOOL_REGISTRY["meet_create_link"] = {
    "code_reference": "aios.tools.meet.MeetCreateLinkTool"
}
