"""skill.md visibility on /dashboard/agents + per-agent skill page.

Skills are matched by skill.id == agent.id (id-preserving import),
skill.agent_id == agent.id, or skill.skill_type == agent.agent_type.
"""

import contextlib
from datetime import datetime, timedelta, timezone

import jwt

from aios.api.deps import COOKIE_NAME
from aios.db.models import Agent, Skill


@contextlib.asynccontextmanager
async def _cookie(client, user):
    """Dashboard routes authenticate by cookie, not bearer."""
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=60),
        },
        "test-secret",
        algorithm="HS256",
    )
    client.cookies.set(COOKIE_NAME, token)
    try:
        yield
    finally:
        client.cookies.clear()


async def _agent(test_db_session, test_org, name, agent_type):
    agent = Agent(org_id=test_org.id, name=name, agent_type=agent_type)
    test_db_session.add(agent)
    await test_db_session.flush()
    await test_db_session.commit()
    await test_db_session.refresh(agent)
    return agent


async def test_id_preserving_skill_links_and_renders(
    auth_client, test_db_session, test_org, test_user
):
    """skill.id == agent.id (import id-preserving), agent_id NULL — prod shape."""
    agent = await _agent(test_db_session, test_org, "SDR Test", "sdr")
    skill = Skill(
        id=agent.id,
        org_id=test_org.id,
        name="sdr_pattern",
        skill_type="sdr",
        content="# skill.md\nConteúdo do skill",
    )
    test_db_session.add(skill)
    await test_db_session.commit()

    async with _cookie(auth_client, test_user):
        page = await auth_client.get("/dashboard/agents")
        assert page.status_code == 200
        assert f"/dashboard/agents/{agent.id}/skill" in page.text
        resp = await auth_client.get(f"/dashboard/agents/{agent.id}/skill")
        assert resp.status_code == 200
        assert "Conteúdo do skill" in resp.text
        assert skill.name in resp.text


async def test_skill_found_by_skill_type_when_agent_id_null(
    auth_client, test_db_session, test_org, test_user
):
    agent = await _agent(test_db_session, test_org, "Closer Test", "closer")
    skill = Skill(
        org_id=test_org.id,
        name="closer_pattern",
        skill_type="closer",
        content="# closer skill",
    )
    test_db_session.add(skill)
    await test_db_session.commit()

    async with _cookie(auth_client, test_user):
        resp = await auth_client.get(f"/dashboard/agents/{agent.id}/skill")
        assert resp.status_code == 200
        assert "closer skill" in resp.text
