"""SkillStore.list(agent_id=...) must match id-preserving skill rows (skill.id == agent.id)."""

from aios.core.skills import skill_store
from aios.db.backend import db_session
from aios.db.models import Skill


async def _add_skill(skill_id: str, org_id: str, name: str) -> None:
    async with db_session() as db:
        db.add(Skill(id=skill_id, org_id=org_id, name=name, status="published"))
        await db.commit()


async def test_list_matches_id_preserving_rows():
    await _add_skill("a1", "o1", "Orchestrator Business")
    skills = await skill_store.list(agent_id="a1", org_id="o1", status="published")
    assert [s.id for s in skills] == ["a1"]


async def test_list_still_scopes_other_agents():
    await _add_skill("a2", "o1", "Other Skill")
    skills = await skill_store.list(agent_id="a1", org_id="o1")
    assert skills == []
