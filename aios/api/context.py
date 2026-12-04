"""Context API: org-scoped business context aggregator (read-only)."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from aios.api.deps import get_current_user
from aios.core.business_context import build as build_context
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import OrganizationMembership

router = APIRouter(prefix="/api/context", tags=["context"])


async def _user_org_ids(db: DatabaseBackend, user_id: str) -> set[str]:
    rows = (
        await db.execute(select(OrganizationMembership.org_id).where(OrganizationMembership.user_id == user_id))
    ).scalars().all()
    return {str(r) for r in rows}


@router.get("")
async def get_context(
    purpose: str = Query("", description="Purpose/query hint for knowledge hits"),
    org_id: str = Query("", description="Org id (optional; validated against membership)"),
    db: DatabaseBackend = Depends(get_db_backend),
    user=Depends(get_current_user),
):
    allowed = await _user_org_ids(db, user.id)
    if not allowed:
        return {"ok": False, "error": "no org membership", "sections": {}}
    target_org = (org_id or "").strip()
    if not target_org:
        target_org = next(iter(sorted(allowed)))
    if target_org not in allowed:
        return {"ok": False, "error": "org not allowed", "sections": {}}
    payload = await build_context(target_org, purpose)
    return payload
