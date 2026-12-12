"""Internal-CRM fallback for the external CRM tools (hubspot/pipedrive/rdstation).

Those tools were external-API-only: without a token they returned
"token ausente" and the agent lost the lead. The system of record is the
AIOS internal CRM (crm_deals / crm_contacts — the same tables
crm_create_deal writes), so with no external credential configured the
tools operate there first-class. Deal writes delegate to
`aios.core.crm_service` (dedup, owner, versioning, stage events).
"""

import logging

logger = logging.getLogger(__name__)

_DEAL_STAGES = ("prospection", "mql", "sql", "opportunity", "closed_won", "closed_lost")


async def internal_upsert_contact(org_id: str, email: str, name: str = "", source: str = "") -> dict:
    if not org_id or not email:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from sqlalchemy import select

    from aios.core.crm_intelligence import Contact
    from aios.db.engine import async_session

    async with async_session() as s:
        existing = (
            await s.execute(select(Contact).where(Contact.org_id == org_id, Contact.email == email))
        ).scalars().first()
        if existing:
            return {"ok": True, "id": existing.id, "created": False}
        contact = Contact(
            org_id=org_id,
            name=name or email.split("@")[0],
            email=email,
            source=source or "aios_internal",
        )
        s.add(contact)
        try:
            await s.commit()
        except Exception:
            await s.rollback()
            existing = (
                await s.execute(select(Contact).where(Contact.org_id == org_id, Contact.email == email))
            ).scalars().first()
            if existing:
                return {"ok": True, "id": existing.id, "created": False}
            raise
        await s.refresh(contact)
        return {"ok": True, "id": contact.id, "created": True}


async def internal_search_contact(org_id: str, email: str) -> dict | None:
    if not org_id or not email:
        return None
    from sqlalchemy import select

    from aios.core.crm_intelligence import Contact
    from aios.db.engine import async_session

    async with async_session() as s:
        row = (
            await s.execute(select(Contact).where(Contact.org_id == org_id, Contact.email == email))
        ).scalars().first()
        if row is None:
            return None
        return {"id": row.id, "email": row.email, "name": row.name}


async def internal_create_deal(
    org_id: str,
    name: str = "",
    email: str = "",
    value: float = 0,
    stage: str = "prospection",
    source: str = "",
    agent_id: str | None = None,
    phone: str = "",
    extra_data: dict | None = None,
) -> dict:
    if not org_id:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from aios.core import crm_service
    from aios.db.engine import async_session

    clean_stage = crm_service.normalize_stage(stage) or "prospection"
    async with async_session() as s:
        deal, created = await crm_service.create_deal(
            s, org_id, lead_name=name or email, lead_email=email, lead_phone=phone,
            stage=clean_stage, value=float(value or 0), source=source or "aios_internal",
            agent_id=agent_id, changed_by=agent_id, extra_data=extra_data)
        await s.commit()
        return {"ok": True, "id": deal.id, "stage": deal.stage, "created": created}


async def internal_update_deal_by_email(org_id: str, email: str, name: str = "", stage: str = "", agent_id: str | None = None) -> dict:
    """RD Station update_lead against the internal CRM: update the open
    deal for this email (creating a prospection one when absent)."""
    if not org_id or not email:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from aios.core import crm_service
    from aios.db.engine import async_session

    async with async_session() as s:
        deal, _created = await crm_service.create_deal(
            s, org_id, lead_name=name or email, lead_email=email, stage="prospection",
            source="rdstation", agent_id=agent_id, changed_by=agent_id)
        updates: dict = {}
        if name and name != deal.lead_name:
            updates["lead_name"] = name
        if stage and crm_service.normalize_stage(stage):
            updates["stage"] = stage
        if updates:
            deal, _changed = await crm_service.update_deal(
                s, org_id, deal.id, changed_by=agent_id, actor_id=agent_id or "", **updates)
        await s.commit()
        return {"ok": True, "id": deal.id, "stage": deal.stage}


async def internal_add_activity(org_id: str, summary: str = "", email: str = "", deal_id: str = "") -> dict:
    if not org_id:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from sqlalchemy import select

    from aios.core.crm_intelligence import InteractionEvent
    from aios.db.engine import async_session
    from aios.db.models import CrmDeal

    async with async_session() as s:
        if not deal_id and email:
            deal = (
                await s.execute(
                    select(CrmDeal).where(CrmDeal.org_id == org_id, CrmDeal.lead_email == email)
                )
            ).scalars().first()
            deal_id = deal.id if deal else ""
        ev = InteractionEvent(
            org_id=org_id,
            deal_id=deal_id or None,
            channel="crm",
            direction="outbound",
            event_type="activity",
            summary=(summary or "")[:1000],
            source="aios_internal",
        )
        s.add(ev)
        await s.commit()
        await s.refresh(ev)
        return {"ok": True, "id": ev.id}


async def internal_schedule_on_deal(
    org_id: str,
    when_iso: str,
    title: str = "",
    email: str = "",
    name: str = "",
    deal_id: str = "",
    agent_id: str | None = None,
) -> dict:
    """Record a requested meeting on the internal deal (follow-up date +
    booking activity) — the no-Cal.com/no-Google fallback for booking tools.
    Creates a prospection deal when the contact has none yet."""
    if not org_id:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from aios.core import crm_service
    from aios.db.engine import async_session

    async with async_session() as s:
        result = await crm_service.schedule_on_deal(
            s, org_id, when_iso, title=title, email=email, name=name,
            deal_id=deal_id, agent_id=agent_id, changed_by=agent_id)
        await s.commit()
        return result
