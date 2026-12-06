"""SkillStore.list status filter: prompt injection must see published only."""

import pytest

from aios.core.skills import skill_store


@pytest.mark.asyncio
async def test_list_status_filter():
    await skill_store.create(
        agent_id="a1", org_id="o1", name="draft_skill", content="draft content"
    )
    s2 = await skill_store.create(
        agent_id="a1", org_id="o1", name="pub_skill", content="pub content"
    )
    await skill_store.update(s2.id, org_id="o1", status="published")

    all_ = await skill_store.list(agent_id="a1", org_id="o1")
    assert sorted(s.name for s in all_) == ["draft_skill", "pub_skill"]

    pub = await skill_store.list(agent_id="a1", org_id="o1", status="published")
    assert [s.name for s in pub] == ["pub_skill"]
