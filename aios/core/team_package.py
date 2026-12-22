"""Portable team packages: export/import a team as a markdown bundle.

Format (single JSON document; the manifest is authoritative on import and
the markdown files mirror it for humans/git versioning):

    {
      "manifest": {"format": "aios-team-package", "version": 1, ...},
      "agents": [{"slug", "name", "agent_type", "system_prompt",
                  "llm_config", "tools", ..., "reports_to_slug"}],
      "skills": [{"slug", "name", "content", ..., "agent_slug"}],
      "files": {"TEAM.md": "...", "agents/<slug>/AGENT.md": "...",
                "skills/<slug>/SKILL.md": "..."}
    }

Secrets are scrubbed on export (values under keys containing
key/token/secret/password never leave the org). Imported agents and
skills land paused (draft) unless activate=True explicitly says
otherwise; skills land draft unless activate.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from sqlalchemy import func, select

from aios.db.models import Agent, Organization, Skill, Team, team_agents

logger = logging.getLogger(__name__)

PACKAGE_FORMAT = "aios-team-package"
PACKAGE_VERSION = 1
_SECRET_MARKERS = ("api_key", "apikey", "token", "secret", "password", "passwd")


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return slug or "agent"


def _unique_slug(base: str, taken: set[str]) -> str:
    slug = base
    n = 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    taken.add(slug)
    return slug


def _scrub(obj, path: str = "") -> tuple[object, list[str]]:
    """Blank values under secret-looking keys; returns (cleaned, paths)."""
    scrubbed: list[str] = []
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if any(m in str(k).lower() for m in _SECRET_MARKERS):
                out[k] = ""
                scrubbed.append(p)
            else:
                out[k], sub = _scrub(v, p)
                scrubbed.extend(sub)
        return out, scrubbed
    if isinstance(obj, list):
        out_list = []
        for i, v in enumerate(obj):
            cleaned, sub = _scrub(v, f"{path}[{i}]")
            out_list.append(cleaned)
            scrubbed.extend(sub)
        return out_list, scrubbed
    return obj, scrubbed


def _agent_markdown(a: Agent, reports_name: str | None) -> str:
    lines = [f"# {a.name}", "", f"Type: {a.agent_type or 'custom'}"]
    if a.title if hasattr(a, "title") else False:
        lines.append(f"Title: {a.title}")
    if reports_name:
        lines.append(f"Reports to: {reports_name}")
    lines += ["", a.system_prompt or ""]
    return "\n".join(lines) + "\n"


def _skill_markdown(s: Skill) -> str:
    return f"# {s.name}\n\n{s.description or ''}\n\n{s.content or ''}\n"


def _team_markdown(team: Team) -> str:
    return (
        f"# {team.name}\n\nRouting: {team.routing_strategy or 'supervisor'}\n\n"
        "Exported by AIOS team package. Manifest in the bundle is authoritative.\n"
    )


async def export_team_package(db, org_id: str, team_id: str) -> dict:
    team = await db.get(Team, team_id)
    if not team or str(team.org_id) != str(org_id):
        raise ValueError("team_not_found")
    agents = (
        await db.execute(
            select(Agent)
            .join(team_agents, team_agents.c.agent_id == Agent.id)
            .where(team_agents.c.team_id == team.id, Agent.org_id == org_id)
        )
    ).scalars().all()
    by_id = {a.id: a for a in agents}

    scrubbed_all: list[str] = []
    taken_slugs: set[str] = set()
    agent_entries = []
    files = {"TEAM.md": _team_markdown(team)}
    for a in agents:
        slug = _unique_slug(slugify(a.name), taken_slugs)
        llm, s1 = _scrub(a.llm_config or {})
        gov, s2 = _scrub(a.governance_config or {})
        extra, s3 = _scrub(a.extra_data or {})
        mem, s4 = _scrub(a.memory_config or {})
        for sub in (s1, s2, s3, s4):
            scrubbed_all.extend(f"{a.name}:{p}" for p in sub)
        reports_slug = None
        if getattr(a, "reports_to", None) and a.reports_to in by_id:
            reports_slug = slugify(by_id[a.reports_to].name)
        agent_entries.append({
            "slug": slug,
            "name": a.name,
            "agent_type": a.agent_type or "custom",
            "system_prompt": a.system_prompt or "",
            "llm_config": llm,
            "tools": list(a.tools or []),
            "memory_config": mem,
            "governance_config": gov,
            "extra_data": extra,
            "reports_to_slug": reports_slug,
            "status": a.status or "draft",
        })
        files[f"agents/{slug}/AGENT.md"] = _agent_markdown(
            a, by_id[a.reports_to].name if getattr(a, "reports_to", None) in by_id else None
        )

    agent_ids = list(by_id)
    skill_rows = []
    if agent_ids:
        skill_rows = (
            await db.execute(
                select(Skill).where(
                    Skill.org_id == org_id,
                    (Skill.agent_id.in_(agent_ids)) | (Skill.id.in_(agent_ids)),
                )
            )
        ).scalars().all()
    skill_entries = []
    taken_skill_slugs: set[str] = set()
    for s in skill_rows:
        slug = _unique_slug(slugify(s.name), taken_skill_slugs)
        owner = by_id.get(s.agent_id) or by_id.get(s.id)
        skill_entries.append({
            "slug": slug,
            "name": s.name,
            "description": s.description or "",
            "skill_type": s.skill_type or "tool_pattern",
            "content": s.content or "",
            "input_schema": s.input_schema or {},
            "tags": list(s.tags or []),
            "agent_slug": slugify(owner.name) if owner else None,
        })
        files[f"skills/{slug}/SKILL.md"] = _skill_markdown(s)

    def _slug_of(agent_id) -> str | None:
        a = by_id.get(agent_id) if agent_id else None
        return slugify(a.name) if a else None

    manifest = {
        "format": PACKAGE_FORMAT,
        "version": PACKAGE_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "team": {
            "name": team.name,
            "routing_strategy": team.routing_strategy or "supervisor",
            "manager_slug": _slug_of(team.manager_agent_id),
            "orchestrator_slug": _slug_of(getattr(team, "orchestrator_agent_id", None)),
        },
        "agent_slugs": [e["slug"] for e in agent_entries],
        "skill_slugs": [e["slug"] for e in skill_entries],
        "scrubbed_fields": scrubbed_all,
        "excluded": ["conversations", "usage_history", "credentials", "secret_values"],
    }
    return {"manifest": manifest, "agents": agent_entries, "skills": skill_entries, "files": files}


def _validate_package(package) -> dict:
    if not isinstance(package, dict):
        raise ValueError("package must be an object")
    manifest = package.get("manifest") or {}
    if manifest.get("format") != PACKAGE_FORMAT:
        raise ValueError("unsupported package format")
    if int(manifest.get("version") or 0) != PACKAGE_VERSION:
        raise ValueError("unsupported package version")
    if not isinstance(package.get("agents"), list) or not package.get("agents"):
        raise ValueError("package has no agents")
    return manifest


async def _org_names(db, org_id: str, model, extra_filter=None) -> dict[str, object]:
    stmt = select(model).where(model.org_id == org_id)
    if extra_filter is not None:
        stmt = stmt.where(extra_filter)
    rows = (await db.execute(stmt)).scalars().all()
    return {r.name: r for r in rows}


async def preview_team_package(db, org_id: str, package) -> dict:
    manifest = _validate_package(package)
    agent_names = await _org_names(db, org_id, Agent)
    skill_names = await _org_names(db, org_id, Skill)
    team_names = await _org_names(db, org_id, Team)
    team_meta = manifest.get("team") or {}
    warnings = []
    if not team_meta.get("manager_slug"):
        warnings.append("package team has no manager_slug; imported team will have no manager")
    return {
        "team_name": team_meta.get("name"),
        "team_collision": bool(team_meta.get("name") in team_names),
        "agents": [
            {"slug": e.get("slug"), "name": e.get("name"), "collision": e.get("name") in agent_names}
            for e in (package.get("agents") or [])
        ],
        "skills": [
            {"slug": e.get("slug"), "name": e.get("name"), "collision": e.get("name") in skill_names}
            for e in (package.get("skills") or [])
        ],
        "warnings": warnings,
    }


def _resolve_collision_name(name: str, taken: dict) -> str:
    candidate = name
    n = 2
    while candidate in taken:
        candidate = f"{name} ({n})"
        n += 1
    return candidate


async def import_team_package(db, org_id: str, package, *, collision: str = "rename", activate: bool = False) -> dict:
    manifest = _validate_package(package)
    if collision not in ("rename", "skip"):
        raise ValueError("collision must be rename or skip")

    agent_by_name = await _org_names(db, org_id, Agent)

    # Quota (same gate as agent creation API). Skip-collisions are reused,
    # so they do not count as creations.
    from aios.config import PLANS, settings

    org = await db.get(Organization, org_id)
    if not org:
        raise ValueError("org_not_found")
    plan = ((org.extra_data or {}).get("plan", "free") if org else "free")
    if not settings.internal_mode and plan not in ("unlimited",):
        max_agents = int(PLANS.get(plan, PLANS["free"]).get("max_agents", 2))
        current = (await db.execute(
            select(func.count(Agent.id)).where(Agent.org_id == org_id)
        )).scalar() or 0
        to_create = sum(
            1 for e in (package.get("agents") or [])
            if collision != "skip" or str(e.get("name") or "") not in agent_by_name
        )
        if current + to_create > max_agents:
            raise ValueError(f"quota max_agents {max_agents} for {plan}: import needs {to_create} more")
    skill_by_name = await _org_names(db, org_id, Skill)
    team_by_name = await _org_names(db, org_id, Team)
    team_meta = manifest.get("team") or {}

    slug_map: dict[str, str] = {}
    created_agents: list[dict] = []
    reused_agents: list[dict] = []
    new_agents: dict[str, Agent] = {}
    for entry in package.get("agents") or []:
        slug = str(entry.get("slug") or slugify(str(entry.get("name") or "agent")))
        name = str(entry.get("name") or slug)
        if name in agent_by_name:
            if collision == "skip":
                existing = agent_by_name[name]
                slug_map[slug] = existing.id
                reused_agents.append({"slug": slug, "id": existing.id, "name": name})
                continue
            name = _resolve_collision_name(name, agent_by_name)
        agent = Agent(
            org_id=org_id,
            name=name,
            agent_type=str(entry.get("agent_type") or "custom"),
            system_prompt=str(entry.get("system_prompt") or ""),
            llm_config=entry.get("llm_config") or {},
            tools=list(entry.get("tools") or []),
            memory_config=entry.get("memory_config") or {},
            governance_config=entry.get("governance_config") or {},
            extra_data=entry.get("extra_data") or {},
            status="active" if activate else "draft",
        )
        db.add(agent)
        await db.flush()
        slug_map[slug] = agent.id
        agent_by_name[name] = agent
        new_agents[slug] = agent
        created_agents.append({"slug": slug, "id": agent.id, "name": name})

    # reports_to second pass (created agents only; reused rows untouched).
    for entry in package.get("agents") or []:
        slug = str(entry.get("slug") or slugify(str(entry.get("name") or "agent")))
        parent_slug = entry.get("reports_to_slug")
        agent = new_agents.get(slug)
        if agent is not None and parent_slug and parent_slug in slug_map and slug_map[parent_slug] != agent.id:
            agent.reports_to = slug_map[parent_slug]

    created_skills: list[dict] = []
    reused_skills: list[dict] = []
    for entry in package.get("skills") or []:
        slug = str(entry.get("slug") or slugify(str(entry.get("name") or "skill")))
        name = str(entry.get("name") or slug)
        if name in skill_by_name:
            if collision == "skip":
                reused_skills.append({"slug": slug, "id": skill_by_name[name].id, "name": name})
                continue
            name = _resolve_collision_name(name, skill_by_name)
        skill = Skill(
            org_id=org_id,
            agent_id=slug_map.get(str(entry.get("agent_slug") or "")),
            name=name,
            description=str(entry.get("description") or ""),
            skill_type=str(entry.get("skill_type") or "tool_pattern"),
            content=str(entry.get("content") or ""),
            input_schema=entry.get("input_schema") or {},
            tags=list(entry.get("tags") or []),
            status="published" if activate else "draft",
        )
        db.add(skill)
        await db.flush()
        skill_by_name[name] = skill
        created_skills.append({"slug": slug, "id": skill.id, "name": name})

    team_name = str(team_meta.get("name") or "Imported team")
    team = team_by_name.get(team_name)
    team_created = False
    if team is not None and collision == "rename":
        team_name = _resolve_collision_name(team_name, team_by_name)
        team = None
    if team is None:
        team = Team(
            org_id=org_id,
            name=team_name,
            routing_strategy=str(team_meta.get("routing_strategy") or "supervisor"),
            manager_agent_id=slug_map.get(str(team_meta.get("manager_slug") or "")),
            orchestrator_agent_id=slug_map.get(str(team_meta.get("orchestrator_slug") or "")),
            extra_data={"package_import": {"format": PACKAGE_FORMAT, "at": datetime.now(timezone.utc).isoformat()}},
        )
        db.add(team)
        await db.flush()
        team_created = True
    else:
        if not team.manager_agent_id and team_meta.get("manager_slug") in slug_map:
            team.manager_agent_id = slug_map[team_meta["manager_slug"]]

    member_ids = list(dict.fromkeys(slug_map.values()))
    if member_ids:
        existing_members = set(
            (await db.execute(
                select(team_agents.c.agent_id).where(team_agents.c.team_id == team.id)
            )).scalars().all()
        )
        for mid in member_ids:
            if mid not in existing_members:
                await db.execute(team_agents.insert().values(team_id=team.id, agent_id=mid))

    return {
        "team_id": team.id,
        "team_name": team.name,
        "team_created": team_created,
        "created_agents": created_agents,
        "reused_agents": reused_agents,
        "created_skills": created_skills,
        "reused_skills": reused_skills,
        "activated": bool(activate),
    }
