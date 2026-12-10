"""Settings key test behind the pages.dev proxy (screenshot: bare "✗ 403").

Two regressions:
- dashboard_csrf rejected the pages.dev Referer (base_url is the internal
  origin), so /dashboard/settings/test returned the _problem 403 body and the
  UI rendered only "403".
- /settings/test called OpenRouter's public /models, which returns 200 for
  any bearer; it must call /auth/key, which actually validates the key.
"""

import contextlib
from datetime import datetime, timedelta, timezone

import pytest


@contextlib.asynccontextmanager
async def _cookie(client, user):
    import jwt

    from aios.api.deps import COOKIE_NAME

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


class _Resp:
    status_code = 200
    text = ""

    def json(self):
        return {"data": {"label": "sk-or-v1-...test"}}


class _Client:
    seen = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        _Client.seen["url"] = url
        _Client.seen["auth"] = (headers or {}).get("Authorization")
        return _Resp()

    async def post(self, url, headers=None, json=None):
        return _Resp()


@pytest.fixture(autouse=True)
def _mock_httpx(monkeypatch):
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: _Client())


async def test_openrouter_test_uses_auth_key_and_strips_whitespace(async_client, test_user):
    _Client.seen = {}
    async with _cookie(async_client, test_user):
        r = await async_client.post(
            "/dashboard/settings/test",
            data={"provider": "openrouter", "openrouter_api_key": " sk-or-typed\n"},
            headers={"Referer": "https://abos-e8i.pages.dev/dashboard/settings"},
        )
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert _Client.seen["url"].endswith("/auth/key")
    assert _Client.seen["auth"] == "Bearer sk-or-typed"


async def test_csrf_accepts_pages_dev_referer(async_client, test_user):
    async with _cookie(async_client, test_user):
        r = await async_client.post(
            "/dashboard/settings/test",
            data={"provider": "openrouter", "openrouter_api_key": "sk-or-typed"},
            headers={"Referer": "https://abos-e8i.pages.dev/dashboard/settings"},
        )
    assert r.status_code == 200, r.text


async def test_csrf_accepts_x_public_host_without_referer(async_client, test_user):
    """Real proxy flow: Workers fetch drops Referer/Origin and cloudflared
    overwrites X-Forwarded-Host, so only x-public-host carries the origin."""
    async with _cookie(async_client, test_user):
        r = await async_client.post(
            "/dashboard/settings/test",
            data={"provider": "openrouter", "openrouter_api_key": "sk-or-typed"},
            headers={"x-public-host": "abos-e8i.pages.dev"},
        )
    assert r.status_code == 200, r.text


async def test_csrf_rejects_pages_dev_suffix_attack(async_client, test_user):
    async with _cookie(async_client, test_user):
        r = await async_client.post(
            "/dashboard/settings/test",
            data={"provider": "openrouter", "openrouter_api_key": "sk-or-typed"},
            headers={"Referer": "https://evil.pages.dev.evil.com/dashboard/settings"},
        )
    assert r.status_code == 403, r.text
    assert "CSRF" in r.json().get("detail", "")
