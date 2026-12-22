"""UI fase 1 (OpenBot simplicity patterns): collapsible sidebar groups +
settings tabs. Cards/fields stay in one form — only visibility changes."""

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
async def test_settings_tabs_cover_all_cards(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    resp = await async_client.get("/dashboard/settings")
    assert resp.status_code == 200, resp.text
    html = resp.text
    for tab in ("servicos", "agentes", "operacao"):
        assert f'data-settings-tab="{tab}"' in html
    # every form card belongs to exactly one tab group
    assert html.count("data-settings-group=") == 8
    assert html.count('data-settings-group="servicos"') == 4  # LLM, Storage, SMTP, Stripe
    assert html.count('data-settings-group="agentes"') == 2  # Jornada, Proatividade
    assert html.count('data-settings-group="operacao"') == 2  # Agendamento, Alertas
    # hidden-tab fields still submit: names all present in the one form
    for field in ("openrouter_api_key", "stripe_secret_key", "weekly_report_email", "pending_expiry_days"):
        assert f'name="{field}"' in html
    assert "activate('servicos')" in html


@pytest.mark.asyncio(loop_scope="function")
async def test_nav_groups_collapsible_assets(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    resp = await async_client.get("/dashboard/settings")
    assert resp.status_code == 200, resp.text
    assert "aios_nav_groups_folded" in resp.text
    assert "aios-group-toggle" in resp.text
    assert ".nav-group.folded>a" in resp.text


@pytest.mark.asyncio(loop_scope="function")
async def test_settings_save_still_works(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    resp = await async_client.post(
        "/dashboard/settings/save",
        data={"pending_expiry_days": "9", "weekly_report_email": "ops@empresa.com"},
        headers={"Referer": "http://test/dashboard/settings"},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    await test_session.refresh(test_org)
    assert (test_org.extra_data or {}).get("pending_expiry_days") == 9
    assert (test_org.extra_data or {}).get("weekly_report_email") == "ops@empresa.com"
