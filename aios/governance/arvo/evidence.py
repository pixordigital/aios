"""ARVO-absorbed Financial Evidence Pack. Only records actually linked to the finding."""
from __future__ import annotations

from sqlalchemy import select

from aios.db.backend import db_session
from aios.governance.arvo.models import Finding, FindingEvidence


async def build_pack(finding_id: str, org_id: str, *, session=None) -> dict:
    """Return evidence pack for finding `finding_id`, scoped to `org_id`. Empty dict if not found."""
    async def _build(s) -> dict:
        f = await s.get(Finding, finding_id)
        if not f or f.org_id != org_id:
            return {}
        evs = (await s.execute(
            select(FindingEvidence).where(FindingEvidence.finding_id == finding_id)
        )).scalars().all()
        return {
            "finding": {
                "id": f.id,
                "title": f.title,
                "exposure": f.exposure_amount,
                "status": f.status,
                "severity": f.severity,
            },
            "evidences": [{"kind": e.kind, "content": e.content} for e in evs],
            "provenance": f.provenance,
            "evidence_pack": f.evidence_pack,
        }

    if session is not None:
        return await _build(session)
    async with db_session() as s:
        return await _build(s)
