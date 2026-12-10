"""Dashboard Agent Packs menu removed (backend frozen); OnePersonOS shows the single agent."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from aios.config import settings


def _cookie(user):
    return jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


@pytest.mark.asyncio(loop_scope="function")
async def test_agent_packs_dashboard_routes_removed(async_client, test_user):
    async_client.cookies.set("aios_token", _cookie(test_user))
    for path in ("/dashboard/agent-packs", "/dashboard/agent-packs/design"):
        r = await async_client.get(path)
        assert r.status_code == 404, (path, r.status_code, r.text[:200])


@pytest.mark.asyncio(loop_scope="function")
async def test_one_person_shows_single_agent(async_client, test_user):
    async_client.cookies.set("aios_token", _cookie(test_user))
    r = await async_client.get("/dashboard/one_person")
    assert r.status_code == 200, r.text[:500]
    assert "Seu agente" in r.text
    assert "Ver meu agente" in r.text
    assert "/dashboard/agent-packs" not in r.text
    assert "Pacotes instalados" not in r.text
