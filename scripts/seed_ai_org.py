#!/usr/bin/env python3
"""Wire an existing org into an AI-employee org (OCP + HITL + owner escalation).

Idempotent by name. Assumes agents already exist (`scripts/seed_internal_teams.py`
or the dashboard). This adds the missing organizational layer: departments,
human/agent membership, bounded authority grants, notify_human on every agent,
and strict OCP default-deny so nothing runs on implicit permission.

    python3 scripts/seed_ai_org.py --org-slug pixor --user-id <founder-uuid>
    python3 scripts/seed_ai_org.py --org-slug pixor --user-id <uuid> --apply

Dry-run by default. No secrets, no network, no external side effects.
"""

import argparse
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from aios.db.backend import db_session
from aios.db.models import Agent, Organization, User
from aios.governance.ocp import (
    DEFAULT_DEPARTMENTS,
    AuthorityGrant,
    Department,
    DepartmentMember,
    set_ocp_policy,
)

AGENT_ACTIONS = ["task:transition", "task:create", "decision:propose", "task:read"]
HUMAN_ACTIONS = ["*"]

# Agent name prefix -> department slug. Anything unmapped lands in operations.
AGENT_DEPARTMENT = {
    "sales": "commercial",
    "lead": "commercial",
    "dev": "engineering",
    "frontend": "engineering",
    "backend": "engineering",
    "red": "security-ai-soc",
    "blue": "security-ai-soc",
    "orchestrator": "executive-secretary",
    "manager": "operations",
    "ops": "operations",
}


def _dept_slug(agent_name: str) -> str:
    head = agent_name.split("-")[0].lower()
    return AGENT_DEPARTMENT.get(head, "operations")


def _valid_from() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _valid_until(days: int) -> datetime | None:
    if days <= 0:
        return None
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=days)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--org-slug", required=True)
    ap.add_argument("--user-id", default="", help="founder/coordinator user id")
    ap.add_argument("--grant-days", type=int, default=0, help="0 = no expiry")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    async with db_session() as db:
        org = (await db.execute(
            select(Organization).where(Organization.slug == args.org_slug)
        )).scalars().first()
        if not org:
            print(f"! org '{args.org_slug}' not found")
            return 1

        founder = None
        if args.user_id:
            founder = await db.get(User, args.user_id)
        if founder is None:
            founder = (await db.execute(
                select(User).where(User.role.in_(["admin", "org_admin", "superadmin"]))
            )).scalars().first()
        if founder is None:
            print("! no founder user found; pass --user-id")
            return 1

        depts = {
            d.slug: d for d in (await db.execute(
                select(Department).where(Department.org_id == org.id)
            )).scalars().all()
        }
        for spec in DEFAULT_DEPARTMENTS:
            if spec["slug"] in depts:
                print(f"= department {spec['slug']}")
                continue
            d = Department(org_id=org.id, **spec)
            db.add(d)
            await db.flush()
            depts[d.slug] = d
            print(f"+ department {spec['slug']}")

        # Founder is the coordinator every escalation lands on.
        member_rows = (await db.execute(
            select(DepartmentMember).where(
                DepartmentMember.org_id == org.id,
                DepartmentMember.member_type == "human",
                DepartmentMember.user_id == founder.id,
            )
        )).scalars().all()
        if not member_rows:
            db.add(DepartmentMember(
                org_id=org.id, department_id=depts["executive-secretary"].id,
                member_type="human", user_id=founder.id,
                title="Owner / coordinator", is_manager=True,
            ))
            print(f"+ human member {founder.id} -> executive-secretary")

        agents = (await db.execute(
            select(Agent).where(Agent.org_id == org.id, Agent.status == "active")
        )).scalars().all()
        for agent in agents:
            dept = depts[_dept_slug(agent.name)]
            is_manager = "manager" in agent.name.lower()
            existing = (await db.execute(
                select(DepartmentMember).where(
                    DepartmentMember.org_id == org.id,
                    DepartmentMember.member_type == "agent",
                    DepartmentMember.agent_id == agent.id,
                    DepartmentMember.department_id == dept.id,
                )
            )).scalars().first()
            if not existing:
                db.add(DepartmentMember(
                    org_id=org.id, department_id=dept.id, member_type="agent",
                    agent_id=agent.id, title=agent.name, is_manager=is_manager,
                ))
                print(f"+ agent member {agent.name} -> {dept.slug}")

            grant = (await db.execute(
                select(AuthorityGrant).where(
                    AuthorityGrant.org_id == org.id,
                    AuthorityGrant.subject_type == "agent",
                    AuthorityGrant.subject_id == agent.id,
                    AuthorityGrant.role == "employee",
                )
            )).scalars().first()
            if not grant:
                db.add(AuthorityGrant(
                    org_id=org.id, department_id=dept.id,
                    subject_type="agent", subject_id=agent.id,
                    role="employee", actions=AGENT_ACTIONS,
                    max_decision_level=1,
                    valid_from=_valid_from(), valid_until=_valid_until(args.grant_days),
                    granted_by=founder.id,
                ))
                print(f"+ grant employee -> {agent.name}")

            tools = list(agent.tools or [])
            gov = dict(agent.governance_config or {})
            changed = False
            if "notify_human" not in tools:
                tools.append("notify_human")
                changed = True
            if not gov.get("hitl_enabled", True):
                gov["hitl_enabled"] = True
                changed = True
            if not (gov.get("autonomous", True) or gov.get("autonomy") == "autonomous"):
                gov["autonomous"] = True
                changed = True
            if changed:
                agent.tools = tools
                agent.governance_config = gov
                print(f"~ tools/hitl {agent.name}")

        human_grant = (await db.execute(
            select(AuthorityGrant).where(
                AuthorityGrant.org_id == org.id,
                AuthorityGrant.subject_type == "human",
                AuthorityGrant.subject_id == founder.id,
                AuthorityGrant.role == "coordinator",
            )
        )).scalars().first()
        if not human_grant:
            db.add(AuthorityGrant(
                org_id=org.id, department_id=depts["executive-secretary"].id,
                subject_type="human", subject_id=founder.id,
                role="coordinator", actions=HUMAN_ACTIONS,
                max_decision_level=3,
                valid_from=_valid_from(), valid_until=_valid_until(args.grant_days),
                granted_by=founder.id,
            ))
            print(f"+ grant coordinator -> {founder.id}")

        extra = dict(org.extra_data or {})
        org.extra_data = set_ocp_policy(extra, strict_default_deny=True)
        print("= OCP strict_default_deny on")

        if not args.apply:
            print("DRY RUN — no changes persisted. Re-run with --apply")
            return 0
        await db.commit()
        print("OK")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
