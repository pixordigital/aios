#!/usr/bin/env python3
"""Tenant isolation probe (Batch 8 SaaS readiness): cross-org read under RLS context.

Binds an org context via db_session(org_id=...) and counts org-scoped rows:
- own org rows visible (sanity)
- other org rows must be 0 -> cross-tenant leak fails the probe

Expected pre-rollout state: AIOS_RLS_CONTEXT_ENABLED=false or scaffold not
applied -> RLS_NOT_ENABLED, exit 0 (not a leak verdict).

Run inside app container / deployment environment:
    python scripts/rls_tenant_probe.py --org-id <org-uuid> --other-org-id <org-uuid>
"""
import argparse
import asyncio

from sqlalchemy import func, select

from aios.db.backend import db_session
from aios.db.models import OrganizationMembership
from aios.db.rls import rls_context_enabled


async def _org_membership_count(db, org_id: str) -> int:
    stmt = (
        select(func.count())
        .select_from(OrganizationMembership)
        .where(OrganizationMembership.org_id == org_id)
    )
    return (await db.execute(stmt)).scalar_one()


async def main() -> int:
    ap = argparse.ArgumentParser(description="Tenant isolation probe (RLS cross-org read)")
    ap.add_argument("--org-id", required=True, help="org context to bind")
    ap.add_argument("--other-org-id", required=True, help="foreign org whose rows must be invisible")
    args = ap.parse_args()
    if args.org_id == args.other_org_id:
        print("FAIL org_ids_must_differ")
        return 2
    rls_on = rls_context_enabled()
    async with db_session(org_id=args.org_id) as db:
        own = await _org_membership_count(db, args.org_id)
        foreign = await _org_membership_count(db, args.other_org_id)
    if not rls_on:
        print(f"RLS_NOT_ENABLED own_visible={own} foreign_visible={foreign}")
        return 0
    verdict = "LEAK" if foreign > 0 else "ISOLATED"
    print(
        f"PROBE org={args.org_id} other_org={args.other_org_id} "
        f"own_visible={own} foreign_visible={foreign} verdict={verdict}"
    )
    return 1 if foreign > 0 else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
