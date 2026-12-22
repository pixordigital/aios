"""Skills API — CRUD + search for reusable agent patterns."""

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from aios.api.deps import get_current_user
from aios.core.skills import skill_store
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import Agent, EvalRun, Organization, Skill, SkillVersion, User
from aios.governance.security import record_cross_tenant_block_if_mismatch
from aios.governance.skill_lifecycle import SkillLifecycleError, transition_skill

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/skills", tags=["skills"])


async def _raise_skill_not_found_or_cross_tenant(
    *,
    db: DatabaseBackend,
    skill_id: str,
    user: User,
    source: str,
) -> None:
    skill = await db.get(Skill, skill_id)
    try:
        recorded = await record_cross_tenant_block_if_mismatch(
            db,
            org_id=str(user.org_id),
            resource=skill,
            source=source,
            actor_type="human",
            actor_id=str(user.id) if user.id else None,
            payload={"skill_id": str(skill_id)},
        )
        if recorded is not None:
            await db.commit()
    except Exception:
        logger.exception("cross-tenant skill probe failed skill_id=%s", skill_id)
    raise HTTPException(404, "Skill not found")


class SkillCreate(BaseModel):
    agent_id: str | None = None
    name: str = Field(min_length=1, max_length=255)
    description: str = ""
    skill_type: str = "tool_pattern"
    content: str = ""
    input_schema: dict = {}
    tags: list[str] = []


class SkillUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    content: str | None = None
    tags: list[str] | None = None


class SkillImportUrl(BaseModel):
    url: str = Field(min_length=5, max_length=2000)
    agent_id: str = Field(min_length=1, max_length=36)


class SkillTransition(BaseModel):
    target: str = Field(min_length=1, max_length=20)


@router.get("")
async def list_skills(
    agent_id: str = "",
    q: str = "",
    user: User = Depends(get_current_user),
):
    skills = await skill_store.list(agent_id=agent_id, q=q, org_id=user.org_id)
    return {"skills": skills}


@router.post("")
async def create_skill(
    body: SkillCreate,
    user: User = Depends(get_current_user),
):
    skill = await skill_store.create(
        agent_id=body.agent_id,
        org_id=user.org_id,
        name=body.name,
        description=body.description,
        skill_type=body.skill_type,
        content=body.content,
        input_schema=body.input_schema,
        tags=body.tags,
    )
    return skill


@router.put("/{skill_id}")
async def update_skill(
    skill_id: str,
    body: SkillUpdate,
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    skill = await skill_store.update(skill_id, org_id=user.org_id, **fields)
    if not skill:
        await _raise_skill_not_found_or_cross_tenant(
            db=db, skill_id=skill_id, user=user, source="skills.api.update_skill"
        )
    return skill


@router.delete("/{skill_id}")
async def delete_skill(
    skill_id: str,
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    ok = await skill_store.delete(skill_id, org_id=user.org_id)
    if not ok:
        await _raise_skill_not_found_or_cross_tenant(
            db=db, skill_id=skill_id, user=user, source="skills.api.delete_skill"
        )
    return {"ok": True}


@router.post("/{skill_id}/transition")
async def transition_skill_route(
    skill_id: str,
    body: SkillTransition,
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    skill = await skill_store.get(skill_id, org_id=user.org_id)
    if not skill:
        await _raise_skill_not_found_or_cross_tenant(
            db=db, skill_id=skill_id, user=user, source="skills.api.transition_skill"
        )
    org = await db.get(Organization, user.org_id)
    founder = bool(org and ((org.extra_data or {}).get("founder_user_id") == user.id or user.role == "owner"))
    try:
        changed = transition_skill(skill, body.target, founder_approved=founder, actor=user.id)
    except SkillLifecycleError as exc:
        raise HTTPException(400, str(exc)) from exc
    await skill_store.update(skill_id, org_id=user.org_id, status=changed.status)
    if changed.status == "published":
        # Immutable publish snapshot — restore source for this skill.
        from sqlalchemy import func as _func
        from sqlalchemy import select as _select

        _cnt = (await db.execute(
            _select(_func.count(SkillVersion.id)).where(SkillVersion.skill_id == skill_id)
        )).scalar() or 0
        db.add(SkillVersion(
            skill_id=skill_id,
            org_id=user.org_id,
            version=int(_cnt) + 1,
            name=skill.name,
            description=skill.description or "",
            content=skill.content or "",
            skill_type=skill.skill_type or "tool_pattern",
            input_schema=skill.input_schema or {},
            tags=skill.tags or [],
            status="published",
            created_by=user.id,
        ))
        await db.commit()
    return {"id": skill_id, "status": changed.status, "actor": user.id}


@router.get("/{skill_id}/versions")
async def list_skill_versions(
    skill_id: str,
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    skill = await skill_store.get(skill_id, org_id=user.org_id)
    if not skill:
        await _raise_skill_not_found_or_cross_tenant(
            db=db, skill_id=skill_id, user=user, source="skills.api.list_skill_versions"
        )
    from sqlalchemy import select as _select

    rows = (await db.execute(
        _select(SkillVersion)
        .where(SkillVersion.skill_id == skill_id, SkillVersion.org_id == user.org_id)
        .order_by(SkillVersion.version.desc())
    )).scalars().all()
    return [
        {
            "id": v.id, "version": v.version, "name": v.name, "status": v.status,
            "created_by": v.created_by,
            "created_at": v.created_at.isoformat() if v.created_at else None,
            "content_chars": len(v.content or ""),
        }
        for v in rows
    ]


@router.post("/{skill_id}/versions/{version_id}/restore")
async def restore_skill_version(
    skill_id: str,
    version_id: str,
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    skill = await skill_store.get(skill_id, org_id=user.org_id)
    if not skill:
        await _raise_skill_not_found_or_cross_tenant(
            db=db, skill_id=skill_id, user=user, source="skills.api.restore_skill_version"
        )
    ver = await db.get(SkillVersion, version_id)
    if not ver or ver.skill_id != skill_id or str(ver.org_id) != str(user.org_id):
        raise HTTPException(404, "Skill version not found")
    await skill_store.update(
        skill_id,
        org_id=user.org_id,
        name=ver.name,
        description=ver.description,
        content=ver.content,
        skill_type=ver.skill_type,
        input_schema=ver.input_schema or {},
        tags=ver.tags or [],
    )
    return {"ok": True, "restored_from_version": ver.version}


class SkillTestRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    agent_id: str | None = None


async def _run_skill_test_output(agent, instruction: str, db) -> str:
    """One behavioral test run of a skill against an agent (Skill Studio)."""
    from aios.core.agent import AgentRuntime

    return await AgentRuntime(agent).run("", instruction, db)


@router.post("/{skill_id}/test")
async def test_skill(
    skill_id: str,
    body: SkillTestRequest,
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Run the skill's instructions against an agent with a test prompt.

    Records an EvalRun (avg_score 1/0 by non-empty, non-failure output) so
    test history survives re-runs of the same skill.
    """
    skill = await skill_store.get(skill_id, org_id=user.org_id)
    if not skill:
        await _raise_skill_not_found_or_cross_tenant(
            db=db, skill_id=skill_id, user=user, source="skills.api.test_skill"
        )
    if not (skill.content or "").strip():
        raise HTTPException(422, "skill has no content to test")
    agent_id = body.agent_id or skill.agent_id or skill.id
    agent = await db.get(Agent, agent_id)
    if not agent or str(agent.org_id) != str(user.org_id):
        raise HTTPException(422, "test requires an agent in this org (skill.agent_id or agent_id)")
    from aios.core.agent import is_failed_run

    instruction = f"{skill.content}\n\n---\nTest request:\n{body.prompt}"
    output = await _run_skill_test_output(agent, instruction, db)
    ok = bool((output or "").strip()) and not is_failed_run(output)
    er = EvalRun(
        agent_id=agent.id,
        org_id=user.org_id,
        judge_model=str((agent.llm_config or {}).get("model") or ""),
        avg_score=1.0 if ok else 0.0,
        results=[{
            "skill_id": skill_id, "prompt": body.prompt[:2000],
            "output": str(output or "")[:4000], "ok": ok,
        }],
        extra_data={"kind": "skill_test", "skill_id": skill_id},
    )
    db.add(er)
    await db.commit()
    return {"ok": ok, "eval_run_id": er.id, "output": str(output or "")[:4000], "avg_score": er.avg_score}


@router.post("/{skill_id}/apply")
async def apply_skill(
    skill_id: str,
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Increment usage count and return skill content for injection."""
    skill = await skill_store.get(skill_id, org_id=user.org_id)
    if not skill:
        await _raise_skill_not_found_or_cross_tenant(
            db=db, skill_id=skill_id, user=user, source="skills.api.apply_skill"
        )
    await skill_store.increment_usage(skill_id, org_id=user.org_id)
    return {
        "skill_id": skill.id,
        "name": skill.name,
        "content": skill.content,
        "description": skill.description,
    }


@router.post("/import-url")
async def import_skill_from_url(
    body: SkillImportUrl,
    user: User = Depends(get_current_user),
):
    """Import skill from internet URL (GitHub raw, skills.sh, gist, etc)."""
    import re
    import httpx

    url = body.url.strip()
    # Convert GitHub blob to raw
    if "github.com" in url and "/blob/" in url:
        url = url.replace("github.com", "raw.githubusercontent.com").replace("/blob/", "/")
    # skills.sh -> raw
    if "skills.sh" in url:
        # try to fetch raw via skills.sh API or direct
        pass

    from aios.tools.ssrf import check_url

    # Redirects are followed manually so every hop is SSRF-checked. httpx with
    # follow_redirects=True would happily follow a github URL to
    # 169.254.169.254 and hand cloud credentials to whoever imported the skill.
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            current = url
            resp = None
            for _ in range(5):
                blocked = check_url(current)
                if blocked:
                    raise HTTPException(400, f"URL bloqueada: {blocked}")
                resp = await client.get(current, headers={"User-Agent": "AIOS-Skill-Importer/1.0"})
                if resp.status_code not in (301, 302, 303, 307, 308):
                    break
                nxt = resp.headers.get("location", "")
                if not nxt:
                    break
                from urllib.parse import urljoin

                current = urljoin(current, nxt)
            else:
                raise HTTPException(400, "redirecionamentos demais")
            if resp is None or resp.status_code != 200:
                raise HTTPException(400, f"Falha ao buscar URL: {resp.status_code if resp else '?'} {(resp.text[:500] if resp else '')}")
            raw = resp.text
            # limit size
            if len(raw) > 200000:
                raise HTTPException(400, "Arquivo muito grande (>200k)")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"Erro ao buscar URL: {e}")

    # Try parse as JSON first
    import json
    name = ""
    description = ""
    content = ""
    skill_type = "tool_pattern"
    tags = []
    input_schema = {}

    raw_strip = raw.strip()
    if raw_strip.startswith("{") and raw_strip.endswith("}"):
        try:
            data = json.loads(raw_strip)
            name = data.get("name", "") or data.get("title", "")
            description = data.get("description", "")
            content = data.get("content", "") or data.get("prompt", "") or data.get("body", "")
            skill_type = data.get("skill_type", "tool_pattern")
            tags = data.get("tags", [])
            input_schema = data.get("input_schema", {})
            if not content and isinstance(data, dict):
                content = raw_strip[:5000]
        except Exception:
            pass

    if not content:
        # Try frontmatter markdown: ---\nname: ...\n---\ncontent
        fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", raw, re.DOTALL)
        if fm_match:
            fm_raw, body_md = fm_match.groups()
            # simple yaml parse for name/description
            for line in fm_raw.split("\n"):
                if ":" in line:
                    k, v = line.split(":", 1)
                    k = k.strip().lower()
                    v = v.strip().strip('"').strip("'")
                    if k == "name":
                        name = v
                    elif k == "description":
                        description = v
                    elif k in ("skill_type", "type"):
                        skill_type = v
                    elif k == "tags":
                        # tags: [a, b] or a, b
                        v = v.strip("[]")
                        tags = [t.strip().strip('"').strip("'") for t in v.split(",") if t.strip()]
            content = body_md.strip()
        else:
            # Plain markdown: use filename from URL as name
            content = raw.strip()
            # try to extract title from first # heading
            m = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
            if m:
                name = m.group(1).strip()[:100]
            if not name:
                # fallback to URL last part
                name = url.split("/")[-1].split("?")[0].split("#")[0][:100] or "imported-skill"
                name = re.sub(r"\.(md|json|txt)$", "", name)

    if not name:
        name = url.split("/")[-1][:100] or "imported-skill"
    if not description:
        description = f"Importado de {url[:100]}"

    # Clean up
    name = name.strip()[:255]
    description = description.strip()[:1000]
    content = content.strip()[:50000]
    if not content:
        raise HTTPException(400, "Conteúdo vazio após parse")

    skill = await skill_store.create(
        agent_id=body.agent_id,
        org_id=user.org_id,
        name=name,
        description=description,
        skill_type=skill_type,
        content=content,
        input_schema=input_schema,
        tags=tags,
    )
    return {"ok": True, "skill_id": skill.id, "name": skill.name, "url": url}
