"""UI fase 2: agent form prompt-first card (create only) + sticky section nav.
Same form/fields underneath — only entry affordance and navigation change."""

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


@pytest.mark.asyncio(loop_scope="function")
async def test_new_agent_has_prompt_first_and_section_nav(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    resp = await async_client.get("/dashboard/agents/new")
    assert resp.status_code == 200, resp.text
    html = resp.text
    assert 'id="prompt-first-card"' in html
    assert "Descreva o trabalho do agente" in html
    assert 'data-solution="whatsapp_atendente"' in html
    assert "applyPromptFirst" in html
    # prefill target fields still exist (simple mode review step)
    assert 'name="business_description"' in html
    assert 'id="name"' in html
    # sticky section nav + targets
    assert 'id="agent-sections-nav"' in html
    for sec in ("sec-basicas", "sec-prompt", "sec-modelo", "sec-ferramentas", "sec-skills", "sec-memoria"):
        assert f'id="{sec}"' in html
        assert f'href="#{sec}"' in html


@pytest.mark.asyncio(loop_scope="function")
async def test_edit_agent_has_section_nav_without_prompt_first(async_client, test_session, test_org, test_user):
    from aios.db.models import Agent

    agent = Agent(org_id=test_org.id, name="Zeca Vendas", status="active")
    test_session.add(agent)
    await test_session.commit()
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    resp = await async_client.get(f"/dashboard/agents/{agent.id}/edit")
    assert resp.status_code == 200, resp.text
    assert 'id="prompt-first-card"' not in resp.text  # create-only affordance
    assert 'id="agent-sections-nav"' in resp.text
    assert 'id="sec-prompt"' in resp.text
