"""GET /dashboard/skills — org-scoped skill list."""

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


async def _skill(test_db_session, org, name, skill_type="tool_pattern", agent_id=None):
    skill = Skill(
        org_id=org.id,
        name=name,
        skill_type=skill_type,
        content=f"# {name}",
        agent_id=agent_id,
    )
    test_db_session.add(skill)
    await test_db_session.commit()
    return skill


async def test_skills_page_lists_org_skills(
    auth_client, test_db_session, test_org, test_user
):
    await _skill(test_db_session, test_org, "sdr_pattern", skill_type="sdr")
    await _skill(test_db_session, test_org, "closer_pattern", skill_type="closer")

    async with _cookie(auth_client, test_user):
        resp = await auth_client.get("/dashboard/skills")
        assert resp.status_code == 200
        assert "sdr_pattern" in resp.text
        assert "closer_pattern" in resp.text


async def test_skills_page_scopes_to_org(
    auth_client, test_db_session, test_org, test_user, second_org
):
    await _skill(test_db_session, second_org, "other_org_skill")

    async with _cookie(auth_client, test_user):
        resp = await auth_client.get("/dashboard/skills")
        assert resp.status_code == 200
        assert "other_org_skill" not in resp.text


async def test_skills_page_empty_state(
    auth_client, test_db_session, test_org, test_user
):
    async with _cookie(auth_client, test_user):
        resp = await auth_client.get("/dashboard/skills")
        assert resp.status_code == 200
        assert "Nenhuma habilidade" in resp.text


async def test_skills_page_skill_with_agent_links_to_skill_page(
    auth_client, test_db_session, test_org, test_user
):
    agent = Agent(org_id=test_org.id, name="SDR Test", agent_type="sdr")
    test_db_session.add(agent)
    await test_db_session.flush()
    await test_db_session.commit()
    await test_db_session.refresh(agent)

    skill = Skill(
        org_id=test_org.id,
        name="sdr_pattern",
        skill_type="sdr",
        content="# sdr_pattern",
        agent_id=agent.id,
    )
    test_db_session.add(skill)
    await test_db_session.commit()

    async with _cookie(auth_client, test_user):
        resp = await auth_client.get("/dashboard/skills")
        assert resp.status_code == 200
        assert "sdr_pattern" in resp.text
        assert f'href="/dashboard/agents/{agent.id}/skill"' in resp.text


async def test_standalone_skill_edit_page_via_skill_id(
    auth_client, test_db_session, test_org, test_user
):
    skill = await _skill(test_db_session, test_org, "standalone_skill", skill_type="tool_pattern")
    async with _cookie(auth_client, test_user):
        resp = await auth_client.get(f"/dashboard/agents/{skill.id}/skill")
        assert resp.status_code == 200
        assert "standalone_skill" in resp.text
        assert "# standalone_skill" in resp.text
        page = await auth_client.get("/dashboard/skills")
        assert f'href="/dashboard/agents/{skill.id}/skill"' in page.text
