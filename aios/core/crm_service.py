"""Single write path for CRM deals.

Every surface (agent tools, REST, dashboard, internal fallback, handoff)
goes through here so stage validation, probability sync, CrmDealVersion
audit rows, discount flags and `crm.stage_changed.*` publication happen
exactly once per move, whoever drives it.

Sessions: functions flush, callers commit (handoff joins caller's txn).
Stage events publish after flush, best-effort — a rollback by the caller
after this point is a programming error, not a flow.

HITL does NOT live here: approval gating is the runtime's job
(action_policy classify + AgentRuntime). This module records; it never
creates PendingAction and never blocks on discount (flag-only, Deal Desk).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

STAGES = ("prospection", "mql", "sql", "opportunity", "closed_won", "closed_lost")
OPEN_STAGES = ("prospection", "mql", "sql", "opportunity")
CLOSED_STAGES = ("closed_won", "closed_lost")
# Board-era aliases folded into the canonical six.
STAGE_ALIASES = {"qualification": "mql", "proposal": "opportunity", "negotiation": "opportunity"}


def normalize_stage(stage: str | None) -> str | None:
    s = str(stage or "").strip().lower()
    if not s:
        return None
    s = STAGE_ALIASES.get(s, s)
    return s if s in STAGES else None


def canonical_stage(stage: str | None) -> str:
    return normalize_stage(stage) or str(stage or "")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_dt(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except Exception:
            return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _digits(value) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def probability_for(stage: str, score: int = 0) -> tuple[float, datetime | None]:
    sc = int(score or 0)
    if stage == "closed_won":
        return 100.0, _now()
    if stage == "closed_lost":
        return 0.0, _now()
    if stage == "opportunity":
        return round(min(80 + (sc / 5), 95), 1), _now() + timedelta(days=14)
    if stage == "sql":
        return round(min(50 + (sc / 3), 75), 1), _now() + timedelta(days=30)
    if stage == "mql":
        return round(min(20 + (sc / 4), 45), 1), _now() + timedelta(days=60)
    return round(min(sc / 5, 15), 1), _now() + timedelta(days=90)


def _version(db, deal, field, old, new, changed_by, changed_by_type="agent", extra=None) -> None:
    from aios.db.models import CrmDealVersion

    db.add(CrmDealVersion(
        deal_id=deal.id, org_id=deal.org_id, changed_by=changed_by,
        changed_by_type=changed_by_type, field=field,
        old_value="" if old is None else str(old),
        new_value="" if new is None else str(new), extra_data=extra or {},
    ))


async def _discount_flag(db, deal, org_id, old_value, new_value, discount_pct, changed_by, changed_by_type) -> dict | None:
    from aios.db.models import AuditLog, Organization
    from aios.governance.deal_desk import discount_flag_for

    org = None
    try:
        org = await db.get(Organization, org_id)
    except Exception:
        org = None
    flag = discount_flag_for(org, float(old_value or 0), float(new_value or 0), discount_pct)
    if flag:
        db.add(AuditLog(org_id=org_id, user_id=changed_by, action="deal_audit",
                        resource_type="crm_deal", resource_id=deal.id, details=flag))
        _version(db, deal, "discount", "", flag["discount"], changed_by, changed_by_type, extra=flag)
    return flag


async def _publish_stage(deal, old_stage, new_stage, actor_id) -> None:
    try:
        from aios.core.events import publish

        await publish(
            f"crm.stage_changed.{new_stage}", deal.org_id,
            {
                "deal_id": deal.id, "lead_name": deal.lead_name,
                "lead_email": deal.lead_email, "old_stage": old_stage,
                "new_stage": new_stage, "value": float(deal.value or 0),
                "pipeline": deal.pipeline, "owner_agent_id": deal.agent_id or "",
            },
            actor_id=actor_id or "",
            idempotency_key=f"crm-stage:{deal.id}:{old_stage}->{new_stage}:{int(time.time() * 1000)}",
        )
    except Exception:
        logger.exception("crm.stage_changed publish failed deal=%s", deal.id)


async def create_deal(db, org_id: str, *, lead_name: str = "", lead_email: str = "",
                      lead_phone: str | None = None, stage: str = "prospection",
                      value: float = 0, source: str = "aios_internal", score: int = 0,
                      pipeline: str = "default", agent_id: str | None = None,
                      team_id: str | None = None, notes: str = "", company: str = "",
                      discount_pct: float | None = None, extra_data: dict | None = None,
                      changed_by: str | None = None, changed_by_type: str = "agent",
                      dedup: bool = True):
    """Create (or dedup-match) a deal. Returns (deal, created)."""
    from sqlalchemy import select

    from aios.db.models import CrmDeal

    if dedup:
        existing = None
        if lead_email:
            existing = (await db.execute(select(CrmDeal).where(
                CrmDeal.org_id == org_id, CrmDeal.lead_email == lead_email,
                CrmDeal.stage.notin_(CLOSED_STAGES)))).scalars().first()
        if existing is None and lead_phone:
            existing = (await db.execute(select(CrmDeal).where(
                CrmDeal.org_id == org_id, CrmDeal.lead_phone == lead_phone,
                CrmDeal.stage.notin_(CLOSED_STAGES)))).scalars().first()
        if existing is not None:
            return existing, False

    clean_stage = normalize_stage(stage) or "prospection"
    prob, close_dt = probability_for(clean_stage, score)
    extra: dict = dict(extra_data or {})
    if notes:
        extra.setdefault("notes", notes[:500])
    if company:
        extra.setdefault("company", company)
    deal = CrmDeal(
        org_id=org_id, lead_name=(lead_name or "")[:255], lead_email=lead_email or "",
        lead_phone=(lead_phone or "")[:50], stage=clean_stage,
        value=float(value or 0), source=source or "aios_internal",
        score=max(0, min(100, int(score or 0))), pipeline=(pipeline or "default")[:50],
        agent_id=agent_id or None, team_id=team_id or None,
        probability=prob, close_date=close_dt, extra_data=extra,
    )
    db.add(deal)
    await db.flush()
    _version(db, deal, "create", "", f"{lead_email}|{clean_stage}|{value}",
             changed_by or agent_id, changed_by_type,
             extra={"company": company, "source": source or "aios_internal"})
    if discount_pct is not None:
        await _discount_flag(db, deal, org_id, 0, float(value or 0), discount_pct,
                             changed_by or agent_id, changed_by_type)
    return deal, True


async def update_deal(db, org_id: str, deal_id: str, *, stage: str | None = None,
                      value: float | None = None, score: int | None = None,
                      lead_name: str | None = None, lead_email: str | None = None,
                      lead_phone: str | None = None, agent_id: str | None = None,
                      team_id: str | None = None, notes: str | None = None,
                      discount_pct: float | None = None, extra_data: dict | None = None,
                      changed_by: str | None = None, changed_by_type: str = "agent",
                      actor_id: str = ""):
    """Update a deal in place. Returns (deal, changed_fields)."""
    from sqlalchemy import select

    from aios.db.models import CrmDeal

    deal = (await db.execute(select(CrmDeal).where(
        CrmDeal.id == deal_id, CrmDeal.org_id == org_id))).scalars().first()
    if deal is None:
        raise LookupError("deal não encontrado")

    new_stage = None
    if stage:
        new_stage = normalize_stage(stage)
        if new_stage is None:
            raise ValueError(f"stage inválido: {stage}")

    old_stage = deal.stage
    old_value = deal.value
    changed: list[str] = []

    if new_stage and new_stage != canonical_stage(old_stage):
        deal.stage = new_stage
        prob, close_dt = probability_for(new_stage, deal.score or 0)
        deal.probability, deal.close_date = prob, close_dt
        changed.append("stage")
    elif new_stage and new_stage != old_stage:
        # alias-only normalization (e.g. proposal -> opportunity): persist canonical
        deal.stage = new_stage
        changed.append("stage")

    if value is not None and float(value) != float(old_value or 0):
        deal.value = float(value)
        changed.append("value")
    if score is not None and int(score) != (deal.score or 0):
        deal.score = max(0, min(100, int(score)))
        changed.append("score")
    for field, new in (("lead_name", lead_name), ("lead_email", lead_email), ("lead_phone", lead_phone)):
        if new:
            setattr(deal, field, new[:255] if field != "lead_phone" else new[:50])
            changed.append(field)
    if agent_id:
        deal.agent_id = agent_id
        changed.append("agent_id")
    if team_id:
        deal.team_id = team_id
        changed.append("team_id")
    if notes:
        deal.extra_data = {**(deal.extra_data or {}), "last_ai_notes": notes[:500]}
    if extra_data:
        deal.extra_data = {**(deal.extra_data or {}), **extra_data}

    if "stage" in changed:
        _version(db, deal, "stage", old_stage, deal.stage, changed_by, changed_by_type)
    if "value" in changed:
        _version(db, deal, "value", old_value, deal.value, changed_by, changed_by_type)
    for field, old in (("score", ""), ("lead_name", ""), ("lead_email", ""),
                       ("lead_phone", ""), ("agent_id", ""), ("team_id", "")):
        if field in changed:
            _version(db, deal, field, old, getattr(deal, field), changed_by, changed_by_type)

    if "value" in changed or discount_pct is not None:
        await _discount_flag(db, deal, org_id, old_value, deal.value, discount_pct,
                             changed_by, changed_by_type)

    await db.flush()
    if "stage" in changed:
        await _publish_stage(deal, old_stage, deal.stage, actor_id or changed_by or "")
    return deal, changed


async def set_follow_up(db, org_id: str, deal_id: str, when_iso: str, note: str = "",
                        changed_by: str | None = None, changed_by_type: str = "agent"):
    from sqlalchemy import select

    from aios.db.models import CrmDeal

    deal = (await db.execute(select(CrmDeal).where(
        CrmDeal.id == deal_id, CrmDeal.org_id == org_id))).scalars().first()
    if deal is None:
        raise LookupError("deal não encontrado")
    prev = (deal.extra_data or {}).get("next_follow_up", "")
    extra = {**(deal.extra_data or {}), "next_follow_up": when_iso}
    if note:
        extra["follow_up_note"] = note[:300]
    deal.extra_data = extra
    _version(db, deal, "next_follow_up", prev, when_iso, changed_by, changed_by_type,
             extra={"note": note[:300]})
    await db.flush()
    return deal


async def schedule_on_deal(db, org_id: str, when_iso: str, title: str = "", email: str = "",
                           name: str = "", deal_id: str = "", agent_id: str | None = None,
                           changed_by: str | None = None):
    """Booking fallback: follow-up date + booking activity on the deal (created if absent)."""
    from sqlalchemy import select

    from aios.core.crm_intelligence import InteractionEvent
    from aios.db.models import CrmDeal

    deal = None
    if deal_id:
        deal = (await db.execute(select(CrmDeal).where(
            CrmDeal.id == deal_id, CrmDeal.org_id == org_id))).scalars().first()
    if deal is None and email:
        deal = (await db.execute(select(CrmDeal).where(
            CrmDeal.org_id == org_id, CrmDeal.lead_email == email,
            CrmDeal.stage.notin_(CLOSED_STAGES)))).scalars().first()
    if deal is None:
        deal, _ = await create_deal(
            db, org_id, lead_name=name or email, lead_email=email, agent_id=agent_id,
            changed_by=changed_by or agent_id, dedup=False)
    deal = await set_follow_up(db, org_id, deal.id, when_iso, note=title,
                               changed_by=changed_by or agent_id)
    ev = InteractionEvent(
        org_id=org_id, deal_id=deal.id, channel="crm", direction="outbound",
        event_type="booking", summary=f"{title} @ {when_iso}".strip()[:1000],
        source="aios_internal")
    db.add(ev)
    await db.flush()
    return {"ok": True, "id": ev.id, "deal_id": deal.id, "next_follow_up": when_iso}


async def delete_deal(db, org_id: str, deal_id: str) -> str:
    from sqlalchemy import select

    from aios.core.crm_intelligence import purge_deal_children
    from aios.db.models import CrmDeal

    deal = (await db.execute(select(CrmDeal).where(
        CrmDeal.id == deal_id, CrmDeal.org_id == org_id))).scalars().first()
    if deal is None:
        raise LookupError("deal não encontrado")
    label = "%s / %s" % (deal.lead_name, deal.stage)
    await purge_deal_children(db, deal.id)
    await db.delete(deal)
    await db.flush()
    return label


async def merge_deals(db, org_id: str, lead_email: str, keep_strategy: str = "oldest",
                      changed_by: str | None = None, changed_by_type: str = "agent") -> dict:
    from sqlalchemy import select, update

    from aios.core.crm_intelligence import InteractionEvent, purge_deal_children
    from aios.db.models import CrmDeal

    deals = (await db.execute(select(CrmDeal).where(
        CrmDeal.org_id == org_id, CrmDeal.lead_email == lead_email
    ).order_by(CrmDeal.created_at))).scalars().all()
    if len(deals) <= 1:
        return {"ok": True, "merged": 0, "message": "Nenhum duplicado encontrado",
                "deals": [d.id for d in deals]}
    if keep_strategy == "highest_value":
        keep = max(deals, key=lambda d: d.value or 0)
    elif keep_strategy == "newest":
        keep = max(deals, key=lambda d: d.created_at)
    else:
        keep = min(deals, key=lambda d: d.created_at)

    combined_notes: list[str] = []
    total_value = keep.value or 0
    merged = 0
    for d in deals:
        if d.id == keep.id:
            continue
        if d.extra_data and d.extra_data.get("notes"):
            combined_notes.append(f"[merged from {d.id[:8]}] {d.extra_data['notes']}")
        total_value = max(total_value, d.value or 0)
        _version(db, keep, "merge", d.id, keep.id, changed_by, changed_by_type,
                 extra={"merged_deal_id": d.id, "merged_stage": d.stage, "merged_value": d.value})
        # Timeline follows the kept deal instead of being unlinked by purge.
        await db.execute(update(InteractionEvent)
                         .where(InteractionEvent.deal_id == d.id)
                         .values(deal_id=keep.id))
        await purge_deal_children(db, d.id)
        await db.delete(d)
        merged += 1
    if combined_notes:
        existing = (keep.extra_data or {}).get("notes", "")
        keep.extra_data = {**(keep.extra_data or {}),
                           "notes": (existing + "\n" if existing else "") + "\n".join(combined_notes)}
    keep.value = total_value
    await db.flush()
    return {"ok": True, "merged": merged, "kept_deal_id": keep.id,
            "deals_before": len(deals),
            "message": f"Mesclados {merged} duplicados no deal {keep.id[:8]}"}


async def ensure_deal_for_contact(db, org_id: str, phone: str | None = None,
                                  name: str | None = None, source: str = "whatsapp",
                                  agent_id: str | None = None, team_id: str | None = None) -> str | None:
    """Handoff entry: open deal for this phone (digits match), creating if absent.

    Fills owner only when the deal has none — first touch owns the lead.
    """
    if not org_id:
        return None
    want = _digits(phone)
    if not want:
        return None
    from sqlalchemy import select

    from aios.db.models import CrmDeal

    rows = (await db.execute(select(CrmDeal).where(
        CrmDeal.org_id == org_id, CrmDeal.stage.notin_(CLOSED_STAGES)))).scalars().all()
    for d in rows:
        if _digits(d.lead_phone) == want:
            if name and not d.lead_name:
                d.lead_name = name
            if agent_id and not d.agent_id:
                d.agent_id = agent_id
            if team_id and not d.team_id:
                d.team_id = team_id
            await db.flush()
            return d.id
    deal, _ = await create_deal(
        db, org_id, lead_name=name or "", lead_phone=phone or "", stage="prospection",
        source=source, agent_id=agent_id, team_id=team_id,
        extra_data={"sdr_touched": True}, changed_by=agent_id, dedup=False)
    return deal.id


async def work_queue(db, org_id: str, *, agent_id: str | None = None,
                     stale_days: int = 7) -> list[dict]:
    """Single derivation behind stale list, publisher and (personal) board.

    Touch = `last_contacted_at` mirror (None when never contacted);
    `days_since_created` is the fallback age basis for stall reporting.
    Stage moves do not refresh touch. TZ-naive and aware values both parse.
    """
    from sqlalchemy import select

    from aios.db.models import CrmDeal

    q = select(CrmDeal).where(CrmDeal.org_id == org_id,
                              CrmDeal.stage.notin_(CLOSED_STAGES))
    if agent_id:
        q = q.where(CrmDeal.agent_id == agent_id)
    deals = (await db.execute(q)).scalars().all()
    now = datetime.now(timezone.utc)
    out: list[dict] = []
    for d in deals:
        ex = d.extra_data or {}
        last_raw = ex.get("last_contacted_at")
        last_dt = _parse_dt(last_raw)
        age = (now - last_dt).days if last_dt else None
        created_dt = _parse_dt(getattr(d, "created_at", None))
        days_since_created = (now - created_dt).days if created_dt else None
        nfu_raw = ex.get("next_follow_up") or ""
        due_dt = _parse_dt(nfu_raw)
        overdue = bool(due_dt and due_dt < now)
        out.append({
            "deal_id": d.id, "lead_name": d.lead_name, "lead_email": d.lead_email,
            "lead_phone": d.lead_phone, "stage": d.stage,
            "canonical_stage": canonical_stage(d.stage), "value": d.value,
            "agent_id": d.agent_id, "team_id": d.team_id,
            "attempts": int(ex.get("attempts", 0) or 0),
            "days_since_contact": age, "days_since_created": days_since_created,
            "is_unengaged": age is None or age >= stale_days,
            "next_follow_up": nfu_raw, "follow_up_due": nfu_raw if overdue else "",
            "days_overdue": (now - due_dt).days if overdue and due_dt else None,
            "note": (ex.get("follow_up_note") or "")[:200],
            "last_summary": ex.get("last_summary", ""),
        })
    return out


async def discount_alerts(db, org_id: str, days: int = 7) -> dict:
    """Audit-only discount deviations in the window (Deal Desk visibility)."""
    from sqlalchemy import select

    from aios.db.models import AuditLog

    cutoff = _now() - timedelta(days=days)
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.org_id == org_id, AuditLog.action == "deal_audit",
        AuditLog.created_at >= cutoff))).scalars().all()
    count, exposure = 0, 0.0
    for r in rows:
        details = r.details if isinstance(r.details, dict) else {}
        exp = float(details.get("exposure") or 0)
        if exp > 0:
            count += 1
            exposure += exp
    return {"count": count, "exposure": round(exposure, 2)}
