"""OpenBot sidebar agent switcher (round 3): active agents pinned on top of
the chat-first sidebar; click opens the agent's filtered inbox."""

import jwt
import pytest

from aios.config import settings


def _cookie_for(user):
    return jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": 0,
            "exp": 4102444800,
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


async def _seed_two_agents(test_session, test_org):
    from aios.db.models import Agent, Conversation

    zeca = Agent(org_id=test_org.id, name="Zeca Vendas", status="active")
    maria = Agent(org_id=test_org.id, name="Maria Suporte", status="active")
    ghost = Agent(org_id=test_org.id, name="Agente Pausado", status="paused")
    test_session.add_all([zeca, maria, ghost])
    await test_session.flush()
    cz = Conversation(
        org_id=test_org.id, agent_id=zeca.id, channel="whatsapp",
        external_id="5511111111", extra_data={"handover": {"status": "human"}},
    )
    cm = Conversation(
        org_id=test_org.id, agent_id=maria.id, channel="whatsapp",
        external_id="5522222222", extra_data={},
    )
    test_session.add_all([cz, cm])
    await test_session.commit()
    return zeca, maria, cz, cm


@pytest.mark.asyncio(loop_scope="function")
async def test_sidebar_chats_lists_active_agents_with_needs_you(
    async_client, test_session, test_org, test_user
):
    zeca, maria, _cz, _cm = await _seed_two_agents(test_session, test_org)
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    resp = await async_client.get("/dashboard/sidebar/chats")
    assert resp.status_code == 200, resp.text
    agents = {a["name"]: a for a in resp.json()["agents"]}
    assert agents["Zeca Vendas"]["needs_you"] is True
    assert agents["Zeca Vendas"]["id"] == zeca.id
    assert agents["Maria Suporte"]["needs_you"] is False
    assert "Agente Pausado" not in agents  # active only


@pytest.mark.asyncio(loop_scope="function")
async def test_conversations_filter_by_agent(async_client, test_session, test_org, test_user):
    zeca, maria, cz, cm = await _seed_two_agents(test_session, test_org)
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    filtered = await async_client.get(f"/dashboard/conversations?agent_id={zeca.id}")
    assert filtered.status_code == 200, filtered.text
    assert cz.id[:16] in filtered.text
    assert cm.id[:16] not in filtered.text

    unfiltered = await async_client.get("/dashboard/conversations")
    assert unfiltered.status_code == 200
    assert cz.id[:16] in unfiltered.text
    assert cm.id[:16] in unfiltered.text


@pytest.mark.asyncio(loop_scope="function")
async def test_base_renders_agents_sidebar_section(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    resp = await async_client.get("/dashboard/settings")
    assert resp.status_code == 200, resp.text
    assert 'id="aios-agents-wrap"' in resp.text
    assert 'id="aios-agents"' in resp.text
    assert "/dashboard/conversations?agent_id=" in resp.text  # JS row href template
