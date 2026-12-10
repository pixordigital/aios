"""Opt-in skill seeding for org packs.

Companion to `aios.core.org_pack`. Seeds short, governed procedures as DB
skills. Runtime already injects skill name/description (agent.py), and curated
docs already inject SOP text into OCP tasks — this module stores named triggers
and a short procedure once, with no new injection path and no extra columns.

Caller owns commit/rollback: dry-run is a real rollback.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import or_, select

from aios.core.content_scan import check_store_text
from aios.core.org_pack import SLUG_RE, _slug
from aios.db.models import Agent, Organization, Skill
from aios.governance.ocp import Department, DepartmentMember


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrgSkillSpec(_Strict):
    agent: str = Field(pattern=SLUG_RE.pattern)
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list, max_length=32)


class OrgSkillsSpec(_Strict):
    org_slug: str = Field(min_length=1, max_length=100)
    version: str = Field(default="1", max_length=40)
    skills: list[OrgSkillSpec] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def _validate(self) -> "OrgSkillsSpec":
        keys = [(s.agent, s.name) for s in self.skills]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate skill name for agent")
        return self


async def _resolve_agent(db, org: Organization, name: str) -> Agent:
    # org-scoped lookup: an agent from another tenant never resolves here
    agent = (await db.execute(
        select(Agent).where(Agent.org_id == org.id, Agent.name == name)
    )).scalars().first()
    if agent is None:
        raise ValueError(f"org '{org.slug}': agent '{name}' not found")
    return agent


async def _tags(db, *, org_id: str, agent_id: str, spec: OrgSkillSpec, version: str) -> list[str]:
    tags = [*spec.tags, f"org_pack:{version}"]
    row = (await db.execute(
        select(DepartmentMember, Department)
        .join(Department, Department.id == DepartmentMember.department_id)
        .where(
            DepartmentMember.org_id == org_id,
            DepartmentMember.member_type == "agent",
            DepartmentMember.agent_id == agent_id,
        )
    )).first()
    if row:
        member, dept = row
        if dept.slug:
            tags.append(f"department:{dept.slug}")
        if member.title:
            tags.append(f"role:{_slug(member.title)}")
    return list(dict.fromkeys(tags))


async def apply_org_skills(db, spec: OrgSkillsSpec) -> dict:
    """Upsert org-packed skills by (org, agent, name). No commit here.

    Preflight resolves every agent and scans every procedure before the first
    write, so a bad spec cannot leave a partial pack behind. Refused content is
    skipped and reported; missing agents fail the whole call.
    """
    org = (await db.execute(
        select(Organization).where(Organization.slug == spec.org_slug)
    )).scalars().first()
    if org is None:
        raise ValueError(f"org '{spec.org_slug}' not found")

    plans = []
    rejected: list[str] = []
    for item in spec.skills:
        agent = await _resolve_agent(db, org, item.agent)
        cleaned = check_store_text(item.content, source=f"org_skill:{item.agent}:{item.name}")
        if cleaned is None:
            rejected.append(item.name)
            continue
        plans.append((item, agent, cleaned))

    report = {
        "org": org.slug,
        "created": 0,
        "updated": 0,
        "rejected": len(rejected),
        "created_names": [],
        "updated_names": [],
        "rejected_names": rejected,
    }
    for item, agent, cleaned in plans:
        tags = await _tags(
            db, org_id=org.id, agent_id=agent.id, spec=item, version=spec.version
        )
        row = (await db.execute(
            select(Skill).where(
                Skill.org_id == org.id,
                or_(Skill.agent_id == agent.id, Skill.id == agent.id),
                Skill.name == item.name,
            )
        )).scalars().first()
        if row is None:
            db.add(Skill(
                org_id=org.id, agent_id=agent.id, name=item.name,
                description=item.description, skill_type="org_procedure",
                content=cleaned, tags=tags, status="published",
                source_conversation_id=None,
            ))
            await db.flush()
            report["created"] += 1
            report["created_names"].append(item.name)
        else:
            row.description = item.description
            row.skill_type = "org_procedure"
            row.content = cleaned
            row.tags = tags
            row.status = "published"
            row.source_conversation_id = None
            report["updated"] += 1
            report["updated_names"].append(item.name)
    return report
