"""Nome da coluna Nome em /dashboard/agents reflete o papel (agent_type_label)."""

import contextlib
from datetime import datetime, timedelta, timezone

import jwt

from aios.api.deps import COOKIE_NAME
from aios.db.models import Agent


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


async def _add_agent(test_db_session, test_org, name, agent_type, llm_config=None):
    agent = Agent(
        org_id=test_org.id, name=name, agent_type=agent_type,
        llm_config=llm_config if llm_config is not None else {"model": "openai/gpt-4o", "temperature": 0.7},
    )
    test_db_session.add(agent)
    await test_db_session.flush()
    await test_db_session.commit()
    return agent


async def test_nome_column_shows_role_label(
    auth_client, test_db_session, test_org, test_user
):
    """Agente com tipo mostra o rótulo do papel no lugar do nome."""
    await _add_agent(test_db_session, test_org, "Agente SDR", "sdr")
    async with _cookie(auth_client, test_user):
        page = await auth_client.get("/dashboard/agents")
        assert page.status_code == 200
        # Nome da célula Nome (link p/ edição) virou o rótulo do tipo.
        assert ">SDR</a>" in page.text
        assert ">Agente SDR</a>" not in page.text


async def test_custom_agent_keeps_name(
    auth_client, test_db_session, test_org, test_user
):
    """Agente sem tipo conhecido (custom) mantém o nome."""
    await _add_agent(test_db_session, test_org, "Meu Agente", "custom")
    async with _cookie(auth_client, test_user):
        page = await auth_client.get("/dashboard/agents")
        assert page.status_code == 200
        assert ">Meu Agente</a>" in page.text


async def test_dashboard_delete_soft_archives_and_strips_model(
    auth_client, test_db_session, test_org, test_user
):
    """Botão Arquivar: soft-archive (row preservada p/ seção de arquivados),
    modelo removido, demais chaves do llm_config intactas."""
    agent = await _add_agent(test_db_session, test_org, "Agente Excluível", "sdr")
    async with _cookie(auth_client, test_user):
        r = await auth_client.get(
            f"/dashboard/agents/{agent.id}/delete", follow_redirects=False,
            headers={"referer": "http://test/dashboard/agents"})
        assert r.status_code == 303
    await test_db_session.refresh(agent)
    assert agent.status == "archived"
    assert not (agent.llm_config or {}).get("model")
    assert agent.llm_config.get("temperature") == 0.7
    async with _cookie(auth_client, test_user):
        page = await auth_client.get("/dashboard/agents")
        assert page.status_code == 200
        assert "Agentes arquivados" in page.text
