"""Voice agents are pixor-org only: visible/working there, hidden+403/404 elsewhere."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from httpx import AsyncClient

from aios.config import settings
from aios.db.models import Organization, User

REF = {"referer": "http://test/dashboard/voice"}


@pytest.fixture
async def pixor_org(test_session):
    org = Organization(name="Pixor", slug="pixor", extra_data={})
    test_session.add(org)
    await test_session.commit()
    await test_session.refresh(org)
    return org


@pytest.fixture
async def pixor_user(test_session, pixor_org):
    from aios.api.auth import _hash_password

    user = User(
        email="pixor-owner@example.com",
        hashed_password=_hash_password("testpass123"),
        org_id=pixor_org.id,
        role="owner",
    )
    test_session.add(user)
    await test_session.commit()
    await test_session.refresh(user)
    return user


def _bearer(user) -> dict:
    tok = jwt.encode(
        {"sub": user.id, "org": user.org_id, "type": "access",
         "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    return {"Authorization": f"Bearer {tok}"}


def _cookie(user) -> str:
    tok = jwt.encode(
        {"sub": user.id, "org": user.org_id, "type": "access",
         "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    return tok


@pytest.mark.asyncio(loop_scope="function")
async def test_pixor_api_providers_and_call(async_client: AsyncClient, pixor_user):
    async_client.headers.update(_bearer(pixor_user))
    r = await async_client.get("/api/voice/providers")
    assert r.status_code == 200
    assert "selfhosted" in r.json()["providers"]

    r = await async_client.post("/api/voice/call", json={"to": "+5511999999999", "script": "Olá, aqui é o SDR."})
    assert r.status_code == 200
    j = r.json()
    assert j["ok"] is True
    assert j["status"] in ("queued", "dialing", "bridge_error")
    assert "conversation_id" in j


@pytest.mark.asyncio(loop_scope="function")
async def test_pixor_channel_create_and_test(async_client: AsyncClient, pixor_user):
    async_client.headers.update(_bearer(pixor_user))
    r = await async_client.post(
        "/api/channels",
        json={"label": "Pixor Voice", "channel_type": "voice", "config": {"provider": "selfhosted"}},
    )
    assert r.status_code == 200
    assert r.json()["channel_type"] == "voice"

    r = await async_client.post("/api/channels/test", json={"channel_type": "voice", "config": {"provider": "selfhosted"}})
    assert r.status_code == 200
    assert "ok" in r.json()


@pytest.mark.asyncio(loop_scope="function")
async def test_non_pixor_whatsapp_ivr_blocked(auth_client: AsyncClient):
    r = await auth_client.get("/api/whatsapp/voice/ivr/synthesize", params={"text": "oi"})
    assert r.status_code == 403


@pytest.mark.asyncio(loop_scope="function")
async def test_pixor_dashboard_voice_visible_and_usable(async_client: AsyncClient, pixor_user):
    async_client.cookies.set("aios_token", _cookie(pixor_user))

    r = await async_client.get("/dashboard/voice")
    assert r.status_code == 200

    r = await async_client.get("/dashboard/agents")
    assert r.status_code == 200
    assert 'href="/dashboard/voice"' in r.text
    assert "Configurar voz" in r.text

    r = await async_client.get("/dashboard/channels")
    assert 'value="voice"' in r.text


@pytest.mark.asyncio(loop_scope="function")
async def test_non_pixor_dashboard_voice_hidden_and_disabled(async_client: AsyncClient, test_user):
    async_client.cookies.set("aios_token", _cookie(test_user))

    r = await async_client.get("/dashboard/voice")
    assert r.status_code == 404

    r = await async_client.get("/dashboard/agents")
    assert r.status_code == 200
    assert 'href="/dashboard/voice"' not in r.text
    assert "Configurar voz" not in r.text

    r = await async_client.get("/dashboard/channels")
    assert r.status_code == 200
    assert 'value="voice"' not in r.text

    r = await async_client.post(
        "/dashboard/channels/save",
        headers={"referer": "http://test/dashboard/channels"},
        data={"label": "Voice X", "channel_type": "voice"},
        follow_redirects=False,
    )
    assert r.status_code == 403

    r = await async_client.post(
        "/dashboard/voice/preview", headers=REF,
        json={"voice": "pm_alex", "text": "oi"},
    )
    assert r.status_code == 404


@pytest.mark.asyncio(loop_scope="function")
async def test_pixor_voice_create_duplicate_name_422(async_client: AsyncClient, pixor_user):
    async_client.cookies.set("aios_token", _cookie(pixor_user))
    payload = {"name": "Voice Dup Pixor", "agent_type": "sdr", "model": "openai/gpt-4o-mini",
               "voice": "pm_alex", "tts_model": "kokoro", "extra_prompt": "", "team_id": ""}
    r1 = await async_client.post("/dashboard/voice/create", headers=REF, data=payload, follow_redirects=False)
    assert r1.status_code == 303
    r2 = await async_client.post("/dashboard/voice/create", headers=REF, data=payload, follow_redirects=False)
    assert r2.status_code == 422
    assert "nome" in r2.text.lower()


@pytest.mark.asyncio(loop_scope="function")
async def test_voice_call_tool_gated_by_org(test_db_session, test_org, pixor_org):
    from aios.tools.voice_call import VoiceCallTool

    t = VoiceCallTool()
    t._org_id = test_org.id
    r = await t.run(to="+5511999999999", script="oi")
    assert "indisponível" in r.get("error", "")

    t2 = VoiceCallTool()
    t2._org_id = pixor_org.id
    r2 = await t2.run(to="+5511999999999", script="oi")
    assert "error" not in r2
