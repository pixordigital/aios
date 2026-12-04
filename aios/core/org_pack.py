"""Org pack: one config -> role-bound agents + OCP structure + shared context.

Companion to `scripts/apply_org_pack.py`. Deliberately narrower than the
single-agent pack system: this defines an organisation, not a downloadable
agent bundle. Caller owns commit/rollback so dry-run is a real rollback.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from aios.core.mission_templates import get_lead_lifecycle_template, lead_lifecycle_template_names
from aios.db.models import Agent, AgentKnowledge, Organization, User
from aios.governance.ocp import (
    AuthorityGrant,
    Department,
    DepartmentMember,
    set_ocp_policy,
)

CONTEXT_TYPE = "internal_document"
AGENT_ACTIONS = ["task:transition", "task:create", "decision:propose", "task:read"]
SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,63}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrgDepartmentSpec(_Strict):
    slug: str = Field(pattern=SLUG_RE.pattern)
    name: str = Field(min_length=1, max_length=120)
    mission: str = ""


class OrgAgentSpec(_Strict):
    name: str = Field(pattern=SLUG_RE.pattern)
    department: str
    title: str = ""
    agent_type: str = Field(default="custom", max_length=50)
    system_prompt: str = ""
    tools: list[str] = Field(default_factory=list, max_length=128)
    actions: list[str] = Field(default_factory=lambda: list(AGENT_ACTIONS))
    max_decision_level: int = Field(default=1, ge=0, le=3)
    manager: bool = False


class OrgDocumentSpec(_Strict):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)
    scope: Literal["org", "agent"]
    agent: str | None = None
    owner: str = Field(default="org-pack", max_length=120)
    version: str = Field(default="1", max_length=40)
    source: str = Field(default="org_pack", max_length=50)
    allowed_agents: list[str] = Field(default_factory=list, max_length=128)


class OrgPackSpec(_Strict):
    org_slug: str = Field(min_length=1, max_length=100)
    version: str = Field(default="1", max_length=40)
    coordinator_user_id: str | None = None
    grant_days: int = Field(default=0, ge=0)
    departments: list[OrgDepartmentSpec] = Field(min_length=1, max_length=64)
    agents: list[OrgAgentSpec] = Field(default_factory=list, max_length=128)
    documents: list[OrgDocumentSpec] = Field(default_factory=list, max_length=256)
    mission_templates: list[str] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def _validate(self) -> "OrgPackSpec":
        dept_slugs = [d.slug for d in self.departments]
        if len(dept_slugs) != len(set(dept_slugs)):
            raise ValueError("duplicate department slug")
        agent_names = [a.name for a in self.agents]
        if len(agent_names) != len(set(agent_names)):
            raise ValueError("duplicate agent name")
        for agent in self.agents:
            if agent.department not in dept_slugs:
                raise ValueError(f"agent {agent.name}: unknown department {agent.department}")
            if "task:transition" not in agent.actions:
                raise ValueError(f"agent {agent.name}: actions must include task:transition")
        for doc in self.documents:
            if doc.scope == "agent":
                if not doc.agent or doc.agent not in agent_names:
                    raise ValueError(f"document {doc.title}: unknown agent {doc.agent}")
            elif doc.agent is not None:
                raise ValueError(f"document {doc.title}: org scope cannot target an agent")
            unknown = [n for n in doc.allowed_agents if n not in agent_names]
            if unknown:
                raise ValueError(f"document {doc.title}: unknown allowed_agents {unknown}")
        doc_keys = [(d.scope, d.agent or "", d.title, _hash(d.content)) for d in self.documents]
        if len(doc_keys) != len(set(doc_keys)):
            raise ValueError("duplicate document")
        known_templates = set(lead_lifecycle_template_names())
        for name in self.mission_templates:
            if name not in known_templates:
                raise ValueError(f"mission template {name}: unknown lead lifecycle template")
        return self


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _valid_until(days: int) -> datetime | None:
    return _now() + timedelta(days=days) if days > 0 else None


def _slug(value: str, n: int = 48) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")[:n] or "doc"


def _hash(content: str) -> str:
    return hashlib.sha256(str(content).encode()).hexdigest()


async def _resolve_coordinator(db, spec: OrgPackSpec) -> User:
    if spec.coordinator_user_id:
        user = await db.get(User, spec.coordinator_user_id)
        if user is None:
            raise ValueError(f"coordinator user {spec.coordinator_user_id} not found")
        return user
    user = (await db.execute(
        select(User).where(User.role.in_(["admin", "org_admin", "superadmin"]))
    )).scalars().first()
    if user is None:
        raise ValueError("no coordinator user; set coordinator_user_id")
    return user


async def _ensure_departments(db, org: Organization, spec: OrgPackSpec) -> tuple[dict, dict]:
    existing = {
        d.slug: d for d in (await db.execute(
            select(Department).where(Department.org_id == org.id)
        )).scalars().all()
    }
    report = {"created": [], "existing": []}
    for item in spec.departments:
        dept = existing.get(item.slug)
        if dept is None:
            dept = Department(
                org_id=org.id, slug=item.slug, name=item.name, mission=item.mission
            )
            db.add(dept)
            await db.flush()
            existing[item.slug] = dept
            report["created"].append(item.slug)
        else:
            report["existing"].append(item.slug)
    return existing, report


async def _ensure_member(db, *, org_id, dept_id, member_type, subject_id, title, manager) -> bool:
    field = DepartmentMember.user_id if member_type == "human" else DepartmentMember.agent_id
    row = (await db.execute(
        select(DepartmentMember).where(
            DepartmentMember.org_id == org_id,
            DepartmentMember.department_id == dept_id,
            DepartmentMember.member_type == member_type,
            field == subject_id,
        )
    )).scalars().first()
    if row:
        return False
    db.add(DepartmentMember(
        org_id=org_id, department_id=dept_id, member_type=member_type,
        user_id=subject_id if member_type == "human" else None,
        agent_id=subject_id if member_type == "agent" else None,
        title=title, is_manager=manager,
    ))
    await db.flush()
    return True


async def _ensure_grant(db, *, org_id, dept_id, subject_type, subject_id, role,
                        actions, level, expires, granted_by) -> bool:
    row = (await db.execute(
        select(AuthorityGrant).where(
            AuthorityGrant.org_id == org_id,
            AuthorityGrant.subject_type == subject_type,
            AuthorityGrant.subject_id == subject_id,
            AuthorityGrant.role == role,
        )
    )).scalars().first()
    if row:
        return False
    db.add(AuthorityGrant(
        org_id=org_id, department_id=dept_id,
        subject_type=subject_type, subject_id=subject_id, role=role,
        actions=list(actions), max_decision_level=level,
        valid_from=_now(), valid_until=expires, granted_by=granted_by,
    ))
    await db.flush()
    return True


async def _ensure_agents(db, org: Organization, spec: OrgPackSpec,
                         depts: dict, coordinator: User) -> tuple[dict, dict]:
    by_name: dict[str, Agent] = {}
    report = {"created": [], "existing": [], "activated": [], "memberships": 0, "grants": 0}
    for item in spec.agents:
        agent = (await db.execute(
            select(Agent).where(Agent.org_id == org.id, Agent.name == item.name)
        )).scalars().first()
        if agent is None:
            agent = Agent(
                org_id=org.id, name=item.name, agent_type=item.agent_type,
                system_prompt=item.system_prompt, tools=list(item.tools),
                status="active",
            )
            db.add(agent)
            await db.flush()
            report["created"].append(item.name)
        else:
            report["existing"].append(item.name)
            if agent.status != "active":
                agent.status = "active"
                report["activated"].append(item.name)
        tools = list(agent.tools or [])
        if "notify_human" not in tools:
            tools.append("notify_human")
        gov = dict(agent.governance_config or {})
        gov["hitl_enabled"] = True
        gov["autonomous"] = True
        agent.tools = tools
        agent.governance_config = gov

        dept = depts[item.department]
        if await _ensure_member(
            db, org_id=org.id, dept_id=dept.id, member_type="agent",
            subject_id=agent.id, title=item.title or item.name, manager=item.manager,
        ):
            report["memberships"] += 1
        if await _ensure_grant(
            db, org_id=org.id, dept_id=dept.id, subject_type="agent",
            subject_id=agent.id, role="employee", actions=item.actions,
            level=item.max_decision_level, expires=_valid_until(spec.grant_days),
            granted_by=coordinator.id,
        ):
            report["grants"] += 1
        by_name[item.name] = agent
    return by_name, report


async def _ensure_documents(db, org: Organization, spec: OrgPackSpec,
                            by_name: dict[str, Agent], coordinator: User) -> dict:
    report = {"created": 0, "updated": 0}
    rows = (await db.execute(
        select(AgentKnowledge).where(
            AgentKnowledge.org_id == org.id,
            AgentKnowledge.knowledge_type == CONTEXT_TYPE,
        )
    )).scalars().all()
    anchor = next(iter(by_name.values()), None)
    if anchor is None:
        anchor = (await db.execute(
            select(Agent).where(Agent.org_id == org.id, Agent.status == "active")
        )).scalars().first()
    for doc in spec.documents:
        target = by_name[doc.agent] if doc.scope == "agent" else None
        content_hash = _hash(doc.content)
        match = None
        for row in rows:
            meta = row.extra_data if isinstance(row.extra_data, dict) else {}
            if (str(meta.get("scope")) == doc.scope
                    and str(meta.get("target_agent_id") or "") == str(target.id if target else "")
                    and str(meta.get("content_hash")) == content_hash):
                match = row
                break
        meta = {
            "kind": "internal_document",
            "scope": doc.scope,
            "target_agent_id": target.id if target else None,
            "owner": doc.owner,
            "version": doc.version,
            "source": doc.source,
            "content_hash": content_hash,
            "title": doc.title,
            "curator_id": coordinator.id,
            "allowed_agents": [by_name[n].id for n in doc.allowed_agents],
        }
        key = f"org_pack:{org.id}:{doc.scope}:{target.id if target else 'org'}:{_slug(doc.title)}:{content_hash[:16]}"
        if match is not None:
            match.key = key
            match.value = doc.content
            match.source = doc.source
            match.extra_data = {**(match.extra_data or {}), **meta}
            report["updated"] += 1
            continue
        if scope_anchor := (target or anchor):
            db.add(AgentKnowledge(
                agent_id=scope_anchor.id, org_id=org.id,
                knowledge_type=CONTEXT_TYPE, key=key, value=doc.content,
                source=doc.source, extra_data=meta,
            ))
            report["created"] += 1
        else:
            raise ValueError("org has no agents; cannot anchor org-scope document")
    return report


async def apply_org_pack(db, spec: OrgPackSpec) -> dict:
    """Idempotently project an org pack into OCP + agents + context.

    No commit here: callers decide. Rollback gives a true dry-run.
    """
    org = (await db.execute(
        select(Organization).where(Organization.slug == spec.org_slug)
    )).scalars().first()
    if org is None:
        raise ValueError(f"org '{spec.org_slug}' not found")
    coordinator = await _resolve_coordinator(db, spec)
    depts, dept_report = await _ensure_departments(db, org, spec)

    coord_dept = depts.get("executive-secretary") or next(iter(depts.values()))
    memberships = 0
    if await _ensure_member(
        db, org_id=org.id, dept_id=coord_dept.id, member_type="human",
        subject_id=coordinator.id, title="Owner / coordinator", manager=True,
    ):
        memberships += 1
    grants = 0
    if await _ensure_grant(
        db, org_id=org.id, dept_id=coord_dept.id, subject_type="human",
        subject_id=coordinator.id, role="coordinator", actions=["*"],
        level=3, expires=_valid_until(spec.grant_days), granted_by=coordinator.id,
    ):
        grants += 1

    by_name, agent_report = await _ensure_agents(db, org, spec, depts, coordinator)
    memberships += agent_report.pop("memberships")
    grants += agent_report.pop("grants")
    doc_report = await _ensure_documents(db, org, spec, by_name, coordinator)

    extra = dict(org.extra_data or {})
    org.extra_data = set_ocp_policy(extra, strict_default_deny=True)

    return {
        "org": org.slug,
        "coordinator": coordinator.id,
        "departments": dept_report,
        "agents": agent_report,
        "memberships_created": memberships,
        "grants_created": grants,
        "documents": doc_report,
        "mission_templates": list(spec.mission_templates),
    }
