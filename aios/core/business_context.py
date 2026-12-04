"""Business context aggregator (read-only, deterministic).

build(org_id, purpose) returns typed sections with provenance.
Sources: Organization, OCP departments/goals/tasks/decisions/events,
CRM accounts (customers), Knowledge records (best-effort).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from aios.db.backend import db_session


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


def _prov(source: str, **meta: Any) -> dict[str, Any]:
    p: dict[str, Any] = {"source": source, "at": _now_iso()}
    p.update(meta)
    return p


async def build(org_id: str, purpose: str) -> dict[str, Any]:
    """Read-only aggregator. Each section: {"items"/"data": ..., "provenance": ...}."""
    if not org_id:
        return {"ok": False, "error": "org_id required", "sections": {}}

    sections: dict[str, Any] = {}

    async with db_session() as db:
        # identity
        try:
            from aios.db.models import Organization

            org = await db.get(Organization, org_id)
            if org is None:
                sections["identity"] = {
                    "data": None,
                    "provenance": _prov("db.organizations", found=False),
                }
            else:
                sections["identity"] = {
                    "data": {
                        "id": org.id,
                        "name": org.name,
                        "slug": org.slug,
                        "is_active": bool(org.is_active),
                    },
                    "provenance": _prov("db.organizations", found=True),
                }
        except Exception as e:
            sections["identity"] = {"data": None, "provenance": _prov("db.organizations", error=str(e))}

        # departments (OCP)
        try:
            from aios.governance.ocp import Department

            rows = (
                await db.execute(
                    select(Department).where(Department.org_id == org_id).order_by(Department.name)
                )
            ).scalars().all()
            sections["departments"] = {
                "items": [
                    {"id": d.id, "name": d.name, "slug": d.slug, "mission": d.mission, "is_active": d.is_active}
                    for d in rows
                ],
                "provenance": _prov("db.departments", count=len(rows)),
            }
        except Exception as e:
            sections["departments"] = {"items": [], "provenance": _prov("db.departments", error=str(e))}

        # objectives (OrgGoal)
        try:
            from aios.governance.ocp import OrgGoal

            rows = (
                await db.execute(
                    select(OrgGoal).where(OrgGoal.org_id == org_id).order_by(OrgGoal.updated_at.desc()).limit(50)
                )
            ).scalars().all()
            sections["objectives"] = {
                "items": [
                    {
                        "id": g.id,
                        "title": g.title,
                        "description": g.description,
                        "metric_name": g.metric_name,
                        "metric_key": getattr(g, "metric_key", None),
                        "period": getattr(g, "period", None),
                        "parent_id": getattr(g, "parent_id", None),
                        "department_id": g.department_id,
                        "owner_department_id": getattr(g, "owner_department_id", None),
                        "status": g.status,
                        "target": g.target,
                        "current": g.current,
                        "baseline": g.baseline,
                    }
                    for g in rows
                ],
                "provenance": _prov("db.org_goals", count=len(rows), limit=50),
            }
        except Exception as e:
            sections["objectives"] = {"items": [], "provenance": _prov("db.org_goals", error=str(e))}

        # customers (CRM accounts best-effort)
        try:
            from aios.db.models import CrmAccount

            rows = (
                await db.execute(
                    select(CrmAccount).where(CrmAccount.org_id == org_id).order_by(CrmAccount.updated_at.desc()).limit(50)
                )
            ).scalars().all()
            sections["customers"] = {
                "items": [
                    {"id": a.id, "name": a.name, "cnpj": a.cnpj, "segment": a.segment}
                    for a in rows
                ],
                "provenance": _prov("db.crm_accounts", count=len(rows), limit=50),
            }
        except Exception:
            # model/table may not exist in some envs; keep deterministic empty
            sections["customers"] = {"items": [], "provenance": _prov("db.crm_accounts", note="unavailable")}

        # open tasks (SharedTask)
        try:
            from aios.governance.ocp import SharedTask

            rows = (
                await db.execute(
                    select(SharedTask)
                    .where(SharedTask.org_id == org_id, SharedTask.status.not_in(["completed", "cancelled"]))
                    .order_by(SharedTask.updated_at.desc())
                    .limit(50)
                )
            ).scalars().all()
            sections["open_tasks"] = {
                "items": [
                    {
                        "id": t.id,
                        "title": t.title,
                        "status": t.status,
                        "priority": t.priority,
                        "responsible_department_id": t.responsible_department_id,
                        "owner_type": t.owner_type,
                        "owner_id": t.owner_id,
                    }
                    for t in rows
                ],
                "provenance": _prov("db.shared_tasks", count=len(rows), limit=50, filter="not completed/cancelled"),
            }
        except Exception as e:
            sections["open_tasks"] = {"items": [], "provenance": _prov("db.shared_tasks", error=str(e))}

        # recent decisions (DecisionRecord)
        try:
            from aios.governance.ocp import DecisionRecord

            rows = (
                await db.execute(
                    select(DecisionRecord)
                    .where(DecisionRecord.org_id == org_id)
                    .order_by(DecisionRecord.created_at.desc())
                    .limit(20)
                )
            ).scalars().all()
            sections["recent_decisions"] = {
                "items": [
                    {
                        "id": d.id,
                        "title": d.title,
                        "status": d.status,
                        "change_type": d.change_type,
                        "level": d.level,
                        "created_at": d.created_at.isoformat() if d.created_at else None,
                    }
                    for d in rows
                ],
                "provenance": _prov("db.decision_records", count=len(rows), limit=20),
            }
        except Exception as e:
            sections["recent_decisions"] = {"items": [], "provenance": _prov("db.decision_records", error=str(e))}

        # knowledge hits (best-effort: search KnowledgeRecord by purpose text)
        try:
            from aios.governance.knowledge import KnowledgeRecord, can_retrieve

            q = (purpose or "").strip()
            rows = []
            if q:
                # simple lexical scan (bounded) to avoid heavy deps; deterministic
                rows = (
                    await db.execute(
                        select(KnowledgeRecord)
                        .where(KnowledgeRecord.org_id == org_id, KnowledgeRecord.deleted_at.is_(None))
                        .order_by(KnowledgeRecord.updated_at.desc())
                        .limit(100)
                    )
                ).scalars().all()
                # filter by query terms in title/content/search_text (very small heuristic)
                terms = [t.lower() for t in q.split() if len(t) >= 3][:8]
                def _match(r):
                    hay = " ".join([r.title or "", r.content or "", r.search_text or ""]).lower()
                    return any(t in hay for t in terms) if terms else True
                rows = [r for r in rows if _match(r)][:10]
            sections["knowledge_hits"] = {
                "items": [
                    {
                        "id": r.id,
                        "title": r.title,
                        "kind": r.kind,
                        "classification": r.classification,
                        "source_type": r.source_type,
                        "source_id": r.source_id,
                    }
                    for r in rows
                ],
                "provenance": _prov("db.knowledge_records", count=len(rows), purpose_preview=(purpose or "")[:120]),
            }
        except Exception as e:
            sections["knowledge_hits"] = {"items": [], "provenance": _prov("db.knowledge_records", error=str(e))}

    return {
        "ok": True,
        "org_id": org_id,
        "purpose": purpose,
        "sections": sections,
        "generated_at": _now_iso(),
    }
