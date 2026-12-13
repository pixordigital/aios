"""Google Meet link generation (temp-event pattern) + owner Slack notify.

httpx is faked at the transport surface (AsyncClient replaced) — no real
Google credentials, so live Meet minting is UNVERIFIED by these tests.
"""

import time
from datetime import datetime, timedelta, timezone

import pytest

import aios.core.meet_link as meet_link
from aios.config import settings
from aios.core.meet_link import (
    MeetLinkError,
    create_google_meet_link,
    get_valid_access_token,
    resolve_meeting_url,
)
from aios.core.org_settings import get_org_secret
from aios.core.secrets import encrypt_secret
from aios.tools.calendar import CalendarListTool, CalendarTool

START = datetime(2026, 12, 21, 13, 0, tzinfo=timezone.utc)  # seg 10:00 BRT
END = START + timedelta(minutes=30)
MEET_LINK = "https://meet.google.com/abc-defg-hij"


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class FakeState:
    handler = None  # fn(method, url, kwargs) -> FakeResponse
    calls = []


class FakeAsyncClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kwargs):
        FakeState.calls.append(("POST", url, kwargs))
        return FakeState.handler("POST", url, kwargs)

    async def delete(self, url, **kwargs):
        FakeState.calls.append(("DELETE", url, kwargs))
        return FakeState.handler("DELETE", url, kwargs)

    async def get(self, url, **kwargs):
        FakeState.calls.append(("GET", url, kwargs))
        return FakeState.handler("GET", url, kwargs)


@pytest.fixture
def fake_http(monkeypatch):
    FakeState.calls = []
    FakeState.handler = None
    monkeypatch.setattr("httpx.AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(settings, "google_client_id", "cid-test")
    monkeypatch.setattr(settings, "google_client_secret", "csec-test")
    return FakeState


async def _seed_org(org, *, provider="", access="", refresh="", expiry=None):
    enc = {}
    if access:
        enc["google_meet_access_token"] = encrypt_secret(access)
    if refresh:
        enc["google_meet_refresh_token"] = encrypt_secret(refresh)
    org_secrets = {}
    if provider:
        org_secrets["meeting_provider"] = provider
    if expiry is not None:
        org_secrets["google_meet_token_expiry"] = str(expiry)
    org.extra_data = {"plan": "pro", "_secrets_enc": enc, "secrets": org_secrets}
    return org


def _future_expiry():
    return int(time.time()) + 3600


# ── create_google_meet_link ──

@pytest.mark.asyncio
async def test_create_full_returns_phone_entrypoint_text(test_org, test_session, fake_http):
    from aios.core.meet_link import create_google_meet_link_full

    await _seed_org(test_org, provider="google_meet", access="tok", expiry=_future_expiry())
    await test_session.commit()

    def handler(method, url, kwargs):
        if method == "POST":
            return FakeResponse(200, {
                "id": "temp9", "hangoutLink": MEET_LINK,
                "conferenceData": {"entryPoints": [
                    {"entryPointType": "VIDEO", "uri": MEET_LINK},
                    {"entryPointType": "PHONE", "uri": "tel:+1-415-655-0000", "accessCode": "9876543210"},
                ]},
            })
        return FakeResponse(204, {})

    fake_http.handler = handler
    link, phone = await create_google_meet_link_full(test_session, str(test_org.id), start_at=START, end_at=END)
    assert link == MEET_LINK
    assert phone == "+1-415-655-0000 (PIN 9876543210)"


def test_zoom_dialin_text_extracts_meeting_id():
    from aios.core.meet import zoom_dialin_text

    txt = zoom_dialin_text("https://zoom.us/j/81234567890?pwd=abc")
    assert "81234567890" in txt and "zoom.us/dial-in" in txt
    assert zoom_dialin_text("https://example.com/x").endswith(".")

@pytest.mark.asyncio
async def test_create_returns_hangout_link_and_deletes_temp(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="google_meet", access="tok", expiry=_future_expiry())
    await test_session.commit()

    def handler(method, url, kwargs):
        if method == "POST":
            return FakeResponse(200, {"id": "temp1", "hangoutLink": MEET_LINK})
        return FakeResponse(204, {})

    fake_http.handler = handler
    link = await create_google_meet_link(test_session, str(test_org.id), summary="x", start_at=START, end_at=END)
    assert link == MEET_LINK

    posts = [c for c in fake_http.calls if c[0] == "POST"]
    deletes = [c for c in fake_http.calls if c[0] == "DELETE"]
    assert len(posts) == 1 and len(deletes) == 1
    _, url, kwargs = posts[0]
    assert url.endswith("/calendars/primary/events")
    assert kwargs["params"] == {"conferenceDataVersion": "1", "sendUpdates": "none"}
    body = kwargs["json"]
    assert body["summary"] == "AIOS meeting (temp)"
    create_req = body["conferenceData"]["createRequest"]
    assert create_req["conferenceSolutionKey"] == {"type": "hangoutsMeet"}
    assert create_req["requestId"]
    assert deletes[0][1].endswith("/calendars/primary/events/temp1")
    assert deletes[0][2]["params"] == {"sendUpdates": "none"}


@pytest.mark.asyncio
async def test_create_retries_once_when_hangout_link_missing(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="google_meet", access="tok", expiry=_future_expiry())
    await test_session.commit()
    posts = {"n": 0}

    def handler(method, url, kwargs):
        if method == "POST":
            posts["n"] += 1
            if posts["n"] == 1:
                return FakeResponse(200, {"id": "temp1"})  # link not ready yet
            return FakeResponse(200, {"id": "temp2", "hangoutLink": MEET_LINK})
        return FakeResponse(204, {})

    fake_http.handler = handler
    link = await create_google_meet_link(test_session, str(test_org.id), start_at=START, end_at=END)
    assert link == MEET_LINK
    assert posts["n"] == 2
    deletes = [c[1] for c in fake_http.calls if c[0] == "DELETE"]
    assert len(deletes) == 2  # both temp events cleaned up


@pytest.mark.asyncio
async def test_create_401_raises_meet_link_error(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="google_meet", access="tok", expiry=_future_expiry())
    await test_session.commit()
    fake_http.handler = lambda m, u, k: FakeResponse(401, {"error": "unauthorized"})
    with pytest.raises(MeetLinkError):
        await create_google_meet_link(test_session, str(test_org.id), start_at=START, end_at=END)
    assert not [c for c in fake_http.calls if c[0] == "DELETE"]


@pytest.mark.asyncio
async def test_create_without_token_raises(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="google_meet")
    await test_session.commit()
    fake_http.handler = lambda m, u, k: pytest.fail("sem token não chama Google")
    with pytest.raises(MeetLinkError):
        await create_google_meet_link(test_session, str(test_org.id), start_at=START, end_at=END)


# ── resolve_meeting_url ──

@pytest.mark.asyncio
async def test_resolve_existing_wins(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="jitsi")
    await test_session.commit()
    fake_http.handler = lambda m, u, k: pytest.fail("existing URL não chama provider")
    url, prov = await resolve_meeting_url(
        test_session, str(test_org.id), existing_url="https://zoom.us/x",
        summary="s", start_at=START, end_at=END,
    )
    assert (url, prov) == ("https://zoom.us/x", "custom")


@pytest.mark.asyncio
async def test_resolve_none_provider(test_org, test_session, fake_http):
    await _seed_org(test_org)
    await test_session.commit()
    fake_http.handler = lambda m, u, k: pytest.fail("provider none não chama Google")
    url, prov = await resolve_meeting_url(test_session, str(test_org.id), start_at=START, end_at=END)
    assert (url, prov) == ("", "none")


@pytest.mark.asyncio
async def test_resolve_jitsi(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="jitsi")
    await test_session.commit()
    url, prov = await resolve_meeting_url(test_session, str(test_org.id), start_at=START, end_at=END)
    assert prov == "jitsi"
    assert url.startswith("https://meet.jit.si/aios-") and len(url) == len("https://meet.jit.si/aios-") + 16


@pytest.mark.asyncio
async def test_resolve_google_fail_does_not_raise(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="google_meet", access="tok", expiry=_future_expiry())
    await test_session.commit()
    fake_http.handler = lambda m, u, k: FakeResponse(500, {"error": "boom"})
    url, prov = await resolve_meeting_url(test_session, str(test_org.id), start_at=START, end_at=END)
    assert (url, prov) == ("", "google_meet_failed")


# ── token refresh ──

@pytest.mark.asyncio
async def test_get_valid_token_fresh_no_refresh(test_org, test_session, fake_http):
    await _seed_org(test_org, access="tok-fresh", expiry=_future_expiry())
    await test_session.commit()
    fake_http.handler = lambda m, u, k: pytest.fail("token fresco não deve refreshar")
    assert await get_valid_access_token(test_session, str(test_org.id)) == "tok-fresh"


@pytest.mark.asyncio
async def test_get_valid_token_expired_refreshes_and_persists(test_org, test_session, fake_http):
    await _seed_org(test_org, access="tok-old", refresh="rt-1", expiry=int(time.time()) - 10)
    await test_session.commit()

    def handler(method, url, kwargs):
        assert url == meet_link.TOKEN_URL
        assert kwargs["data"]["grant_type"] == "refresh_token"
        assert kwargs["data"]["refresh_token"] == "rt-1"
        assert kwargs["data"]["client_id"] == "cid-test"
        return FakeResponse(200, {"access_token": "tok-new", "expires_in": 3600})

    fake_http.handler = handler
    assert await get_valid_access_token(test_session, str(test_org.id)) == "tok-new"
    # persisted (flushed) on the org row, caller-committable
    await test_session.refresh(test_org)
    assert get_org_secret(test_org.extra_data, "google_meet_access_token") == "tok-new"
    assert int(get_org_secret(test_org.extra_data, "google_meet_token_expiry")) > int(time.time())


# ── tool-level: calendar_create_event + owner notify ──

def _future_weekday(days_ahead=3):
    d = datetime.now().date() + timedelta(days=days_ahead)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@pytest.mark.asyncio
async def test_calendar_tool_jitsi_url_and_owner_notify(test_org, test_session, monkeypatch):
    await _seed_org(test_org, provider="jitsi")
    await test_session.commit()

    sent = []

    async def fake_deliver(org_id, msg):
        sent.append((org_id, msg))
        return {"ok": True}

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", fake_deliver)

    d = _future_weekday()
    tool = CalendarTool()
    tool._org_id = str(test_org.id)
    tool._agent_id = "agent-test"
    res = await tool.run(
        title="Reunião cliente", datetime_iso=f"{d}T10:00:00-03:00", duration_min=30,
        attendee_email="lead@x.com", attendee_name="Lead",
    )
    assert res["ok"] is True, res
    assert res["meeting_url"].startswith("https://meet.jit.si/aios-"), res
    assert res["meeting_provider"] == "jitsi"

    lst_tool = CalendarListTool()
    lst_tool._org_id = str(test_org.id)
    lst = await lst_tool.run(time_min=f"{d}T00:00:00-03:00", time_max=f"{d}T23:59:00-03:00")
    mine = [e for e in lst["events"] if e["event_id"] == res["event_id"]]
    assert mine and mine[0]["meeting_url"] == res["meeting_url"]

    assert len(sent) == 1
    org_id_sent, msg = sent[0]
    assert org_id_sent == str(test_org.id)
    assert "Reunião agendada: Reunião cliente" in msg
    assert res["meeting_url"] in msg
    assert "Lead <lead@x.com>" in msg
    assert "(America/Sao_Paulo)" in msg

    # sem convidado: sem link gerado, sem notify
    res2 = await tool.run(title="Interna", datetime_iso=f"{d}T11:00:00-03:00", duration_min=30)
    assert res2["ok"] is True, res2
    assert not res2.get("meeting_url")
    assert len(sent) == 1


def test_google_meet_oauth_routes_registered():
    from aios.api.auth import router

    paths = {getattr(r, "path", "") for r in router.routes}
    assert "/api/auth/google/meet/login" in paths
    assert "/api/auth/google/meet/callback" in paths
    assert "/api/auth/google/meet/disconnect" in paths


@pytest.mark.asyncio
async def test_create_401_force_refresh_then_success(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="google_meet", access="tok-old", refresh="tok-refresh", expiry=_future_expiry())
    await test_session.commit()
    state = {"refresh": 0}

    def handler(method, url, kwargs):
        if "oauth2.googleapis.com/token" in url:
            state["refresh"] += 1
            return FakeResponse(200, {"access_token": "tok-new", "expires_in": 3600})
        if method == "POST":
            auth = (kwargs.get("headers") or {}).get("Authorization", "")
            if auth == "Bearer tok-old":
                return FakeResponse(401, {"error": "unauthorized"})
            assert auth == "Bearer tok-new"
            return FakeResponse(200, {"id": "temp9", "hangoutLink": MEET_LINK})
        return FakeResponse(204, {})

    fake_http.handler = handler
    link = await create_google_meet_link(test_session, str(test_org.id), start_at=START, end_at=END)
    assert link == MEET_LINK
    assert state["refresh"] == 1


@pytest.mark.asyncio
async def test_create_failure_after_first_temp_cleans_up(test_org, test_session, fake_http):
    await _seed_org(test_org, provider="google_meet", access="tok", expiry=_future_expiry())
    await test_session.commit()
    posts = {"n": 0}

    def handler(method, url, kwargs):
        if method == "POST":
            posts["n"] += 1
            if posts["n"] == 1:
                return FakeResponse(200, {"id": "temp1"})  # no link yet
            return FakeResponse(500, {"error": "boom"})
        return FakeResponse(204, {})

    fake_http.handler = handler
    with pytest.raises(MeetLinkError):
        await create_google_meet_link(test_session, str(test_org.id), start_at=START, end_at=END)
    deletes = [c[1] for c in fake_http.calls if c[0] == "DELETE"]
    assert any(d.endswith("/events/temp1") for d in deletes)


@pytest.mark.asyncio
async def test_meet_status_shape_no_token_leak(test_org, test_session, fake_http):
    from aios.core.meet_link import meet_status

    await _seed_org(test_org, provider="google_meet", access="tok-secret", refresh="ref-secret", expiry=_future_expiry())
    test_org.extra_data["secrets"]["google_meet_email"] = "owner@pixor.com"
    await test_session.commit()
    st = await meet_status(test_session, str(test_org.id))
    assert st["connected"] is True
    assert st["provider"] == "google_meet"
    assert st["email"] == "owner@pixor.com"
    assert st["expires_at"]
    assert "tok-secret" not in str(st) and "ref-secret" not in str(st)


# ── create_meeting_unified (normalized facade) ──

@pytest.mark.asyncio
async def test_unified_aios_unconfigured_fails_clean(test_org, test_session, monkeypatch):
    test_org.slug = "pixor"
    await test_session.commit()
    from aios.core.meet import create_meeting_unified

    monkeypatch.setattr(settings, "livekit_url", "")
    monkeypatch.setattr(settings, "livekit_api_key", "")
    monkeypatch.setattr(settings, "livekit_api_secret", "")
    monkeypatch.setattr(settings, "public_base_url", "")
    monkeypatch.setattr(settings, "app_url", "")
    res = await create_meeting_unified(test_session, str(test_org.id), title="x", provider="aios_meet")
    assert res["url"] == "" and res["provider"] == "aios_meet_failed"
    assert res["room"] == "" and res["dial_in_text"] == ""
    assert res["can_join_in_aios"] is False and res["native_only"] is False
    assert res["expires_at"] is None


@pytest.mark.asyncio
async def test_unified_google_without_creds_fails_clean(test_org, test_session, fake_http):
    test_org.slug = "pixor"
    await test_session.commit()
    from aios.core.meet import create_meeting_unified

    await _seed_org(test_org)
    await test_session.commit()
    fake_http.handler = lambda m, u, k: pytest.fail("sem credenciais não chama Google")
    res = await create_meeting_unified(
        test_session, str(test_org.id), title="x", provider="google_meet",
        start_at=START, end_at=END,
    )
    assert res["url"] == "" and res["provider"] == "google_meet_failed"
    assert res["room"] == "" and res["dial_in_text"] == ""
    assert res["native_only"] is True and res["can_join_in_aios"] is False
    assert res["expires_at"] is None


@pytest.mark.asyncio
async def test_unified_google_success_includes_dial_in(test_org, test_session, fake_http):
    test_org.slug = "pixor"
    await test_session.commit()
    from aios.core.meet import create_meeting_unified

    await _seed_org(test_org, provider="google_meet", access="tok", expiry=_future_expiry())
    await test_session.commit()

    def handler(method, url, kwargs):
        if method == "POST":
            return FakeResponse(200, {
                "id": "temp9", "hangoutLink": MEET_LINK,
                "conferenceData": {"entryPoints": [
                    {"entryPointType": "PHONE", "uri": "tel:+1-415-655-0000", "accessCode": "9876543210"},
                ]},
            })
        return FakeResponse(204, {})

    fake_http.handler = handler
    res = await create_meeting_unified(
        test_session, str(test_org.id), title="x", provider="google_meet",
        start_at=START, end_at=END,
    )
    assert res["url"] == MEET_LINK and res["provider"] == "google_meet"
    assert res["room"] == "" and res["expires_at"] is None
    assert "+1-415-655-0000" in res["dial_in_text"] and "9876543210" in res["dial_in_text"]
    assert res["native_only"] is True and res["can_join_in_aios"] is False


@pytest.mark.asyncio
async def test_unified_capability_flags_per_provider(test_org, test_session, monkeypatch):
    test_org.slug = "pixor"
    await test_session.commit()
    from aios.core.meet import create_meeting_unified

    # jitsi: native-only, joinable in browser on jitsi, never inside AIOS
    res = await create_meeting_unified(test_session, str(test_org.id), title="x", provider="jitsi", end_at=END)
    assert res["provider"] == "jitsi" and res["url"].startswith("https://meet.jit.si/aios-")
    assert res["native_only"] is True and res["can_join_in_aios"] is False
    assert res["room"] == "" and res["dial_in_text"] == "" and res["expires_at"] is None

    # zoom unconfigured: fail-clean, still flagged native-only
    monkeypatch.setattr(settings, "zoom_account_id", "")
    monkeypatch.setattr(settings, "zoom_client_id", "")
    monkeypatch.setattr(settings, "zoom_client_secret", "")
    res = await create_meeting_unified(test_session, str(test_org.id), title="x", provider="zoom", end_at=END)
    assert res["url"] == "" and res["provider"] == "zoom_failed"
    assert res["native_only"] is True and res["can_join_in_aios"] is False

    # aios_meet configured: the only provider joinable inside AIOS
    monkeypatch.setattr(settings, "livekit_url", "wss://lk.test")
    monkeypatch.setattr(settings, "livekit_api_key", "APItestkey")
    monkeypatch.setattr(settings, "livekit_api_secret", "testsecret_testsecret_testsecret_1234")
    monkeypatch.setattr(settings, "public_base_url", "https://aios.test")
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret")
    res = await create_meeting_unified(test_session, str(test_org.id), title="x", provider="aios_meet", end_at=END)
    assert res["provider"] == "aios_meet" and res["room"] in res["url"]
    assert res["can_join_in_aios"] is True and res["native_only"] is False
    assert res["dial_in_text"] == "" and res["expires_at"]


@pytest.mark.asyncio
async def test_unified_existing_url_wins(test_org, test_session, fake_http):
    from aios.core.meet import create_meeting_unified

    fake_http.handler = lambda m, u, k: pytest.fail("existing URL não chama provider")
    res = await create_meeting_unified(
        test_session, str(test_org.id), title="x", provider="google_meet",
        existing_url="https://zoom.us/j/81234567890", start_at=START, end_at=END,
    )
    assert res["url"] == "https://zoom.us/j/81234567890" and res["provider"] == "custom"
    assert res["room"] == "" and res["expires_at"] is None
    assert "81234567890" in res["dial_in_text"]
    assert res["native_only"] is True and res["can_join_in_aios"] is False
