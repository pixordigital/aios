"""Post-login deep-link landing (Slack buttons → /dashboard/crm etc.).

Regression: unauthenticated deep links lost their destination at login —
middleware only saved aios_login_next for /dashboard/sso/* and login fell
back to /dashboard home, so Slack CRM/approvals buttons never landed on
their pages for logged-out sessions.
"""
import pytest

from aios.dashboard.app import _safe_login_next


@pytest.mark.parametrize("value,expected", [
    ("/dashboard/crm", "/dashboard/crm"),
    ("/dashboard/approvals?status=pending", "/dashboard/approvals?status=pending"),
    ("/dashboard", "/dashboard"),
    ("/dashboard/sso/x", "/dashboard/sso/x"),
    ("https://evil.example/dashboard/crm", "/dashboard"),
    ("//evil.example/dashboard/crm", "/dashboard"),
    ("/dashboard\\@evil.example", "/dashboard"),
    ("/dashboard/crm\nSet-Cookie: x", "/dashboard"),
    ("/other/page", "/dashboard"),
    ("", "/dashboard"),
])
def test_safe_login_next(value, expected):
    assert _safe_login_next(value) == expected


@pytest.mark.asyncio
async def test_deep_link_survives_login(async_client, test_user):
    r = await async_client.get("/dashboard/crm", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard/login"
    set_cookie = r.headers.get("set-cookie", "")
    assert "aios_login_next=" in set_cookie and "/dashboard/crm" in set_cookie

    r2 = await async_client.post(
        "/dashboard/login",
        data={"email": test_user.email, "password": "testpass123"},
        follow_redirects=False,
    )
    assert r2.status_code == 303
    assert r2.headers["location"] == "/dashboard/crm"


@pytest.mark.asyncio
async def test_login_next_open_redirect_rejected(async_client, test_user):
    async_client.cookies.set("aios_login_next", "https://evil.example/phish", domain="testserver")
    r = await async_client.post(
        "/dashboard/login",
        data={"email": test_user.email, "password": "testpass123"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard"
