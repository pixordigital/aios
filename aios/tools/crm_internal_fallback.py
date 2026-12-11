"""Internal-CRM fallback for the external CRM tools (hubspot/pipedrive/rdstation).

Those tools were external-API-only: without a token they returned
"token ausente" and the agent lost the lead. The system of record is the
AIOS internal CRM (crm_deals / crm_contacts — the same tables
crm_create_deal writes), so with no external credential configured the
tools operate there first-class. External sync remains available when a
scoped credential or explicit token is provided (handled by the tools).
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
) -> dict:
    if not org_id:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from aios.db.engine import async_session
    from aios.db.models import CrmDeal, CrmDealVersion

    clean_stage = stage if stage in _DEAL_STAGES else "prospection"
    async with async_session() as s:
        deal = CrmDeal(
            org_id=org_id,
            lead_name=name or email,
            lead_email=email,
            stage=clean_stage,
            value=float(value or 0),
            source=source or "aios_internal",
            extra_data={},
        )
        s.add(deal)
        await s.flush()
        try:
            s.add(CrmDealVersion(
                deal_id=deal.id, org_id=org_id, changed_by=None, changed_by_type="agent",
                field="create", old_value="", new_value=f"{email}|{clean_stage}|{value}",
                extra_data={"source": source or "aios_internal"},
            ))
        except Exception:
            pass
        await s.commit()
        await s.refresh(deal)
        return {"ok": True, "id": deal.id, "stage": deal.stage}


async def internal_update_deal_by_email(org_id: str, email: str, name: str = "", stage: str = "") -> dict:
    """RD Station update_lead against the internal CRM: update the open
    deal for this email (creating a prospection one when absent)."""
    if not org_id or not email:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from sqlalchemy import select

    from aios.db.engine import async_session
    from aios.db.models import CrmDeal

    async with async_session() as s:
        deal = (
            await s.execute(
                select(CrmDeal).where(
                    CrmDeal.org_id == org_id,
                    CrmDeal.lead_email == email,
                    CrmDeal.stage.notin_(("closed_won", "closed_lost")),
                )
            )
        ).scalars().first()
        if deal is None:
            await s.close()
            return await internal_create_deal(org_id, name=name, email=email, source="rdstation")
        if name:
            deal.lead_name = name
        if stage in _DEAL_STAGES and deal.stage != stage:
            deal.stage = stage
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
) -> dict:
    """Record a requested meeting on the internal deal (follow-up date +
    booking activity) — the no-Cal.com/no-Google fallback for booking tools.
    Creates a prospection deal when the contact has none yet."""
    if not org_id:
        return {"ok": False, "error": "sem org no contexto (agente sem org_id)"}
    from sqlalchemy import select

    from aios.core.crm_intelligence import InteractionEvent
    from aios.db.engine import async_session
    from aios.db.models import CrmDeal, CrmDealVersion

    async with async_session() as s:
        deal = None
        if deal_id:
            deal = (
                await s.execute(select(CrmDeal).where(CrmDeal.id == deal_id, CrmDeal.org_id == org_id))
            ).scalars().first()
        if deal is None and email:
            deal = (
                await s.execute(
                    select(CrmDeal).where(
                        CrmDeal.org_id == org_id,
                        CrmDeal.lead_email == email,
                        CrmDeal.stage.notin_(("closed_won", "closed_lost")),
                    )
                )
            ).scalars().first()
        if deal is None:
            deal = CrmDeal(
                org_id=org_id,
                lead_name=name or email,
                lead_email=email,
                stage="prospection",
                value=0,
                source="aios_internal",
                extra_data={},
            )
            s.add(deal)
            await s.flush()
        prev = (deal.extra_data or {}).get("next_follow_up", "")
        deal.extra_data = {**(deal.extra_data or {}), "next_follow_up": when_iso}
        if title:
            deal.extra_data["follow_up_note"] = title[:300]
        s.add(CrmDealVersion(
            deal_id=deal.id, org_id=org_id, changed_by_type="agent",
            field="next_follow_up", old_value=str(prev), new_value=when_iso,
            extra_data={"note": (title or "")[:300]},
        ))
        ev = InteractionEvent(
            org_id=org_id,
            deal_id=deal.id,
            channel="crm",
            direction="outbound",
            event_type="booking",
            summary=f"{title} @ {when_iso}".strip()[:1000],
            source="aios_internal",
        )
        s.add(ev)
        await s.commit()
        return {"ok": True, "id": ev.id, "deal_id": deal.id, "next_follow_up": when_iso}
