"""Skill rows without an owning agent (video CEvIs9y1uog skill import)."""

import pytest


@pytest.mark.asyncio(loop_scope="function")
async def test_create_skill_without_agent(auth_client):
    r = await auth_client.post("/api/skills", json={
        "name": "standalone",
        "content": "Domain expertise without owner agent",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["agent_id"] is None


@pytest.mark.asyncio(loop_scope="function")
async def test_create_skill_still_requires_agent_when_given(auth_client, test_org, test_session):
    from aios.db.models import Agent
    agent = Agent(name="owner-agent", org_id=test_org.id)
    test_session.add(agent)
    await test_session.commit()
    await test_session.refresh(agent)
    r = await auth_client.post("/api/skills", json={
        "agent_id": agent.id,
        "name": "owned",
        "content": "Owned skill content",
    })
    assert r.status_code == 200, r.text
    assert r.json()["agent_id"] == agent.id
