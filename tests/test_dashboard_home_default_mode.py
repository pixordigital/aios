"""Verify /dashboard renders advanced home by default (dual-tier default fix)."""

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
async def test_dashboard_home_renders_advanced(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    resp = await async_client.get("/dashboard", timeout=10)
    assert resp.status_code == 200, resp.text[:500]
    body = resp.text
    assert "<title>AIOS — Dashboard</title>" in body, "expected advanced home"
    assert "Painel da Empresa" not in body


@pytest.mark.asyncio(loop_scope="function")
async def test_dashboard_home_simple_mode_still_available(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    async_client.cookies.set("aios_view_mode", "simple")
    resp = await async_client.get("/dashboard", timeout=10)
    assert resp.status_code == 200
    assert "Painel da Empresa" in resp.text
