"""AIOS Meet core: LiveKit tokens, signed guest links, provider wiring, minutes gate.

No LiveKit server needed — tokens/webhooks are JWTs verified locally with the
shared secret. Live server connect is covered by the manual docker smoke.
"""

import hashlib
import time
from datetime import timedelta

import pytest

from aios.config import settings
from aios.core import meet as meet_core
from aios.core.meet_link import resolve_meeting_url
from aios.db.models import MeetingSession

KEY = "APItestkey"
SECRET = "testsecret_testsecret_testsecret_1234"


@pytest.fixture(autouse=True)
def _lk_settings(monkeypatch):
    monkeypatch.setattr(settings, "livekit_url", "wss://lk.test")
    monkeypatch.setattr(settings, "livekit_api_key", KEY)
    monkeypatch.setattr(settings, "livekit_api_secret", SECRET)
    monkeypatch.setattr(settings, "public_base_url", "https://aios.test")
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret")


def test_token_roundtrip_claims():
    tok = meet_core.mint_token("aios-room1", "u:user1", "Ana", "member", "org1")
    payload = meet_core.decode_token(tok)
    assert payload is not None
    assert payload["iss"] == KEY
    assert payload["sub"] == "u:user1"
    assert payload["video"]["room"] == "aios-room1"
    assert payload["video"]["roomJoin"] is True
    assert payload["video"]["canPublish"] is True
    assert meet_core.metadata_of(payload) == {"org_id": "org1", "role": "member", "name": "Ana"}


def test_token_viewer_cannot_publish_and_tamper_fails():
    tok = meet_core.mint_token("r", "v:1", "V", "viewer", "o1")
    assert meet_core.decode_token(tok)["video"]["canPublish"] is False
    assert meet_core.decode_token(tok[:-3] + "bad") is None


def test_guest_token_roundtrip_and_room_binding():
    exp = int(time.time()) + 3600
    tok = meet_core.make_guest_token("org1", "aios-room1", exp)
    assert meet_core.verify_guest_token(tok, "aios-room1") == ("org1", exp)
    assert meet_core.verify_guest_token(tok, "aios-other") is None


def test_guest_token_expired_and_tampered_fail():
    tok = meet_core.make_guest_token("org1", "aios-room1", int(time.time()) - 10)
    assert meet_core.verify_guest_token(tok, "aios-room1") is None
    good = meet_core.make_guest_token("org1", "aios-room1", int(time.time()) + 3600)
    assert meet_core.verify_guest_token(good[:-1] + ("0" if good[-1] != "0" else "1"), "aios-room1") is None


def test_webhook_verify_sha256():
    import jwt as pyjwt

    body = b'{"event":"room_finished","room":{"name":"aios-room1"}}'
    claims = {
        "iss": KEY, "sub": "", "iat": int(time.time()), "exp": int(time.time()) + 600,
        "sha256": hashlib.sha256(body).hexdigest(), "jti": "x",
    }
    auth = pyjwt.encode(claims, SECRET, algorithm="HS256")
    assert meet_core.verify_webhook(body, auth) is not None
    assert meet_core.verify_webhook(body + b" ", auth) is None
    assert meet_core.verify_webhook(body, "garbage") is None


@pytest.mark.asyncio
async def test_create_aios_meeting_url_creates_session(test_db_session, test_org):
    url, provider = await meet_core.create_aios_meeting_url(
        test_db_session, str(test_org.id), summary="Reunião cliente"
    )
    assert provider == "aios_meet"
    assert url.startswith("https://aios.test/meet/aios-")
    assert "?t=" in url
    room = url.split("/meet/")[1].split("?")[0]
    sess = await meet_core.get_session(test_db_session, room)
    assert sess is not None
    assert str(sess.org_id) == str(test_org.id)
    assert sess.title == "Reunião cliente"
    assert sess.status == "scheduled"
    # guest token embedded in the URL verifies for that room/org
    token = url.split("?t=")[1]
    verified = meet_core.verify_guest_token(token, room)
    assert verified is not None and verified[0] == str(test_org.id)


@pytest.mark.asyncio
async def test_create_aios_meeting_url_unconfigured_fails_clean(test_db_session, test_org, monkeypatch):
    monkeypatch.setattr(settings, "livekit_api_secret", "")
    url, provider = await meet_core.create_aios_meeting_url(test_db_session, str(test_org.id), summary="x")
    assert (url, provider) == ("", "aios_meet_failed")


@pytest.mark.asyncio
async def test_resolve_meeting_url_aios_provider(test_db_session, test_org):
    if not isinstance(test_org.extra_data, dict):
        test_org.extra_data = {}
    test_org.extra_data["meeting_provider"] = "aios_meet"
    test_org.extra_data["secrets"] = {"meeting_provider": "aios_meet"}
    await test_db_session.commit()
    from datetime import datetime, timezone

    start = datetime.now(timezone.utc)
    url, provider = await resolve_meeting_url(
        test_db_session, str(test_org.id), existing_url="", summary="Demo",
        start_at=start, end_at=start + timedelta(minutes=30),
    )
    assert provider == "aios_meet"
    assert url.startswith("https://aios.test/meet/aios-")
    # existing URL still wins over any provider
    url2, provider2 = await resolve_meeting_url(
        test_db_session, str(test_org.id), existing_url="https://zoom.example/x", summary="Demo",
        start_at=start, end_at=start + timedelta(minutes=30),
    )
    assert (url2, provider2) == ("https://zoom.example/x", "custom")


@pytest.mark.asyncio
async def test_minutes_gate_blocks_when_month_exhausted(test_db_session, test_org):
    allowed, _ = await meet_core.check_meeting_allowed(test_db_session, str(test_org.id))
    assert allowed is True  # pro = 1500 min/month, nothing used yet
    now = meet_core._utcnow_naive()
    test_db_session.add(MeetingSession(
        org_id=str(test_org.id), room_name="aios-old1", title="old", status="ended",
        started_at=now - timedelta(hours=2), ended_at=now - timedelta(hours=1),
        duration_seconds=1500 * 60,
    ))
    await test_db_session.commit()
    allowed, reason = await meet_core.check_meeting_allowed(test_db_session, str(test_org.id))
    assert allowed is False
    assert "Limite mensal" in reason


@pytest.mark.asyncio
async def test_one_live_room_per_org(test_db_session, test_org):
    now = meet_core._utcnow_naive()
    test_db_session.add(MeetingSession(
        org_id=str(test_org.id), room_name="aios-live1", title="live", status="live",
        started_at=now,
    ))
    await test_db_session.commit()
    assert await meet_core.org_has_live_session(test_db_session, str(test_org.id)) is True
    assert await meet_core.org_has_live_session(test_db_session, str(test_org.id), exclude_room="aios-live1") is False


def test_google_state_roundtrip_and_domain_separation():
    exp = int(time.time()) + 600
    state = meet_core.make_google_state("aios-room1", "org1", exp)
    assert meet_core.verify_google_state(state, "aios-room1") == "org1"
    assert meet_core.verify_google_state(state, "aios-other") is None
    # guest token must NOT pass as google state and vice versa
    guest = meet_core.make_guest_token("org1", "aios-room1", exp)
    assert meet_core.verify_google_state(guest, "aios-room1") is None
    assert meet_core.verify_guest_token(state, "aios-room1") is None
    expired = meet_core.make_google_state("aios-room1", "org1", int(time.time()) - 5)
    assert meet_core.verify_google_state(expired, "aios-room1") is None


@pytest.mark.asyncio
async def test_create_link_for_event_writes_meeting_url(test_db_session, test_org):
    test_org.slug = "pixor"
    await test_db_session.commit()
    from aios.core.schedule_service import create_event
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ev = await create_event(
        test_db_session, str(test_org.id), owner_user_id="", title="Call sem convidado",
        start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
    )
    await test_db_session.commit()
    url, room, provider = await meet_core.create_link_for_event(
        test_db_session, str(test_org.id), title=ev.title, event_id=ev.id, end_at=ev.end_at
    )
    await test_db_session.commit()
    assert provider == "aios_meet" and room in url
    sess = await meet_core.get_session(test_db_session, room)
    assert sess is not None and str(sess.calendar_event_id) == str(ev.id)
    await test_db_session.refresh(ev)
    assert ev.meeting_url == url


def test_meet_tool_registered_and_secretary_template():
    from aios.tools.meet import MeetCreateLinkTool
    from aios.tools.registry import TOOL_REGISTRY

    assert TOOL_REGISTRY["meet_create_link"]["code_reference"] == "aios.tools.meet.MeetCreateLinkTool"
    assert MeetCreateLinkTool.name == "meet_create_link"
    from aios.core.tools import _ALLOWED_MODULES, _TOOL_NON_IDEMPOTENT
    from aios.templates import TEMPLATES

    assert "aios.tools.meet" in _ALLOWED_MODULES
    assert "meet_create_link" in _TOOL_NON_IDEMPOTENT
    assert "meet_create_link" in TEMPLATES["personal_assistant"]["tools"]


@pytest.mark.asyncio
async def test_expire_stale_live_ends_old_sessions(test_db_session, test_org):
    now = meet_core._utcnow_naive()
    test_db_session.add_all([
        MeetingSession(org_id=str(test_org.id), room_name="aios-stale1", status="live",
                       started_at=now - timedelta(hours=7)),
        MeetingSession(org_id=str(test_org.id), room_name="aios-fresh1", status="live",
                       started_at=now - timedelta(minutes=5)),
    ])
    await test_db_session.commit()
    assert await meet_core.expire_stale_live(test_db_session, str(test_org.id)) == 1
    await test_db_session.commit()
    stale = await meet_core.get_session(test_db_session, "aios-stale1")
    fresh = await meet_core.get_session(test_db_session, "aios-fresh1")
    assert stale.status == "ended" and stale.duration_seconds >= 7 * 3600 - 60
    assert fresh.status == "live"


@pytest.mark.asyncio
async def test_delete_room_jwt_claims(monkeypatch):
    import hashlib as _hl
    import json as _json

    import httpx
    import jwt as pyjwt

    seen = {}

    class FakeResp:
        status_code = 200

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, content=None, headers=None):
            seen["url"] = url
            seen["body"] = content
            seen["auth"] = (headers or {}).get("Authorization", "")
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    assert await meet_core.delete_room("aios-room1") is True
    assert seen["url"].endswith("/twirp/livekit.RoomService/DeleteRoom")
    payload = pyjwt.decode(seen["auth"].removeprefix("Bearer "), SECRET, algorithms=["HS256"], options={"verify_aud": False})
    assert payload["video"]["roomAdmin"] is True
    assert payload["sha256"] == _hl.sha256(seen["body"]).hexdigest()
    assert _json.loads(seen["body"]) == {"room": "aios-room1"}


@pytest.mark.asyncio
async def test_active_and_close_endpoints(test_db_session, test_org, monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    import aios.core.meet as meet_mod
    from aios.api.deps import get_current_user, get_org_id
    from aios.main import app

    async def _fake_delete(room):
        return True

    monkeypatch.setattr(meet_mod, "delete_room", _fake_delete)
    now = meet_core._utcnow_naive()
    test_db_session.add(MeetingSession(
        org_id=str(test_org.id), room_name="aios-active1", title="Call teste", status="live",
        started_at=now - timedelta(minutes=20),
    ))
    await test_db_session.commit()

    fake_user = SimpleNamespace(id="u-test", email="t@t.test", name="Tester", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        r = client.get("/api/meet/active")
        assert r.status_code == 200, r.text
        assert r.json()["room"] == "aios-active1"
        r = client.post("/api/meet/aios-active1/close")
        assert r.status_code == 200, r.text
        r = client.get("/api/meet/active")
        assert r.json()["room"] is None
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)
    sess = await meet_core.get_session(test_db_session, "aios-active1")
    assert sess.status == "ended" and sess.duration_seconds >= 19 * 60


@pytest.mark.asyncio
async def test_share_link_and_analyze_live_member_only(test_db_session, test_org, monkeypatch):
    test_org.slug = "pixor"
    await test_db_session.commit()
    from datetime import timedelta

    from fastapi.testclient import TestClient

    from aios.core import coach as coach_core
    from aios.db.models import MeetingTranscriptSegment
    from aios.main import app

    async def fake_chat(messages, max_tokens=1500):
        return '{"score_geral": 8.1, "scores": {}, "objecoes_detectadas": [], "acertos": [], "erros": [], "proximos_passos": []}'

    monkeypatch.setattr(coach_core, "_llm_chat", fake_chat)
    now = meet_core._utcnow_naive()
    sess = await meet_core.get_or_create_session(test_db_session, str(test_org.id), "aios-share1", title="ShareLab")
    await test_db_session.commit()
    test_db_session.add(MeetingTranscriptSegment(
        org_id=str(test_org.id), session_id=sess.id, speaker_name="Ana",
        speaker_identity="u:1", text="Vamos fechar por R$ 10 mil.", seg_at=now,
    ))
    await test_db_session.commit()

    client = TestClient(app, raise_server_exceptions=False)
    member_tok = meet_core.mint_token("aios-share1", "u:1", "Owner", "member", str(test_org.id))
    r = client.post("/api/meet/aios-share1/share-link", headers={"x-meet-token": member_tok})
    assert r.status_code == 200, r.text
    link = r.json()["link"]
    room_from_link = link.split("/meet/")[1].split("?")[0]
    assert meet_core.verify_guest_token(link.split("?t=")[1], room_from_link) is not None

    r = client.post("/api/coach/analyze-live", headers={"x-meet-token": member_tok},
                    json={"session_room": "aios-share1"})
    assert r.status_code == 200, r.text
    assert r.json()["score"] == 8.1

    guest_tok = meet_core.mint_token("aios-share1", "g:1", "Guest", "guest", str(test_org.id))
    r = client.post("/api/coach/analyze-live", headers={"x-meet-token": guest_tok},
                    json={"session_room": "aios-share1"})
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_zoom_provider_unconfigured_fails_clean(test_db_session, test_org, monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(settings, "zoom_account_id", "")
    monkeypatch.setattr(settings, "zoom_client_id", "")
    monkeypatch.setattr(settings, "zoom_client_secret", "")
    if not isinstance(test_org.extra_data, dict):
        test_org.extra_data = {}
    test_org.extra_data["meeting_provider"] = "zoom"
    test_org.extra_data["secrets"] = {"meeting_provider": "zoom"}
    await test_db_session.commit()
    start = datetime.now(timezone.utc)
    url, provider = await resolve_meeting_url(
        test_db_session, str(test_org.id), existing_url="", summary="Z",
        start_at=start, end_at=start + timedelta(minutes=30),
    )
    assert (url, provider) == ("", "zoom_failed")


@pytest.mark.asyncio
async def test_provider_override_wins_over_org_setting(test_db_session, test_org, monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(settings, "zoom_account_id", "")
    monkeypatch.setattr(settings, "zoom_client_id", "")
    monkeypatch.setattr(settings, "zoom_client_secret", "")
    if not isinstance(test_org.extra_data, dict):
        test_org.extra_data = {}
    test_org.extra_data["secrets"] = {"meeting_provider": "aios_meet"}
    await test_db_session.commit()
    start = datetime.now(timezone.utc)
    # org default is aios_meet, but per-event override zoom (unconfigured) wins
    url, provider = await resolve_meeting_url(
        test_db_session, str(test_org.id), existing_url="", summary="Z",
        start_at=start, end_at=start + timedelta(minutes=30), provider_override="zoom",
    )
    assert (url, provider) == ("", "zoom_failed")
    # google override unconfigured (no tokens) fails clean too
    url, provider = await resolve_meeting_url(
        test_db_session, str(test_org.id), existing_url="", summary="G",
        start_at=start, end_at=start + timedelta(minutes=30), provider_override="google_meet",
    )
    assert (url, provider) == ("", "google_meet_failed")


@pytest.mark.asyncio
async def test_background_settings_roundtrip(test_db_session, test_org):
    from fastapi.testclient import TestClient

    from aios.main import app

    await meet_core.get_or_create_session(test_db_session, str(test_org.id), "aios-bg1", title="BgLab")
    await test_db_session.commit()
    client = TestClient(app, raise_server_exceptions=False)
    tok = meet_core.mint_token("aios-bg1", "u:1", "Owner", "member", str(test_org.id))
    r = client.get("/api/meet/aios-bg1/background", headers={"x-meet-token": tok})
    assert r.status_code == 200, r.text
    assert r.json() == {"bg_type": "none", "blur": 12, "color": "#08090b", "stock": "", "touchup": 0, "light": 0, "fx_preset": "none"}

    r = client.post("/api/meet/aios-bg1/background", headers={"x-meet-token": tok},
                    json={"bg_type": "blur", "blur": 20, "color": "#112233", "stock": "office1", "touchup": 6, "light": -20, "fx_preset": "warm"})
    assert r.status_code == 200, r.text
    r = client.get("/api/meet/aios-bg1/background", headers={"x-meet-token": tok})
    assert r.json() == {"bg_type": "blur", "blur": 20, "color": "#112233", "stock": "office1", "touchup": 6, "light": -20, "fx_preset": "warm"}

    # guest tokens ack but must NOT persist org defaults over the member's
    guest = meet_core.mint_token("aios-bg1", "g:1", "Guest", "guest", str(test_org.id))
    r = client.post("/api/meet/aios-bg1/background", headers={"x-meet-token": guest},
                    json={"bg_type": "color", "blur": 5, "color": "#ff0000", "stock": "", "touchup": 9, "light": 40, "fx_preset": "mono"})
    assert r.status_code == 200, r.text
    r = client.get("/api/meet/aios-bg1/background", headers={"x-meet-token": tok})
    assert r.json() == {"bg_type": "blur", "blur": 20, "color": "#112233", "stock": "office1", "touchup": 6, "light": -20, "fx_preset": "warm"}

    other = meet_core.mint_token("aios-bg1", "u:2", "Other", "member", "other-org")
    r = client.get("/api/meet/aios-bg1/background", headers={"x-meet-token": other})
    assert r.status_code == 404, r.text


def test_dashboard_meeting_url_uses_public_base():
    assert meet_core.dashboard_meeting_url("aios-room1") == "https://aios.test/dashboard/meet/aios-room1"


@pytest.mark.asyncio
async def test_links_visibility_pixor_only_and_org_default(test_db_session, test_org):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.main import app

    fake_user = SimpleNamespace(id="u-test", email="t@t.test", name="Tester", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)

        # non-pixor org cannot create links at all (either type) nor rooms:
        # they book through pixor's assistant and join via the AIOS guest link
        r = client.post("/api/meet/links", json={"title": "X", "visibility": "dashboard"})
        assert r.status_code == 403, r.text
        assert "Pixor" in r.json()["detail"]
        r = client.post("/api/meet/links", json={"title": "X", "visibility": "public"})
        assert r.status_code == 403, r.text
        r = client.post("/api/meet/rooms", json={})
        assert r.status_code == 403, r.text

        # pixor org asking for dashboard gets the login-required dashboard URL, same room
        test_org.slug = "pixor"
        await test_db_session.commit()
        r = client.post("/api/meet/links", json={"title": "X", "visibility": "dashboard"})
        assert r.status_code == 200, r.text
        link = r.json()["link"]
        room = r.json()["room"]
        assert link == f"https://aios.test/dashboard/meet/{room}"
        assert await meet_core.get_session(test_db_session, room) is not None

        # omitted visibility reads the org default (dashboard for pixor)
        test_org.extra_data = {"plan": "pro", "secrets": {"meet_default_link_visibility": "dashboard"}}
        await test_db_session.commit()
        r = client.post("/api/meet/links", json={"title": "X"})
        assert r.status_code == 200, r.text
        assert "/dashboard/meet/" in r.json()["link"]

        # explicit public still wins over the org default
        r = client.post("/api/meet/links", json={"title": "X", "visibility": "public"})
        assert r.status_code == 200, r.text
        assert "/dashboard/meet/" not in r.json()["link"] and "?t=" in r.json()["link"]

        # back to non-pixor: creation blocked even with dashboard org default
        test_org.slug = "test-org"
        await test_db_session.commit()
        r = client.post("/api/meet/links", json={"title": "X"})
        assert r.status_code == 403, r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)


def test_meet_partial_css_scoped_under_meetapp():
    # Regression: unscoped `main{display:flex}`/`header{...}` in the partial leaked
    # into the dashboard shell (base.html <main class="main"> went flex-row,
    # pushing the landing card right/clipped). Every selector must stay inside #meetApp.
    import re
    from pathlib import Path

    html = (Path(__file__).parent.parent / "aios/dashboard/templates/_meet_app.html").read_text()
    css = html[html.index("<style>") : html.index("</style>")]
    assert css.count("{") == css.count("}")
    for m in re.finditer(r"([^{}]+)\{", css):
        sel = m.group(1).strip().split("\n")[-1].strip()
        if not sel or sel.startswith("@"):
            continue
        for part in sel.split(","):
            assert part.strip().startswith("#meetApp"), f"unscoped meet CSS selector: {part.strip()}"


def test_meet_landing_week_strip_parity():
    # REA logged-in: landing shows current week strip (day buttons) + day info
    # ("Nenhuma reunião agendada para esta data" when no active meeting that day).
    from pathlib import Path

    html = (Path(__file__).parent.parent / "aios/dashboard/templates/_meet_app.html").read_text()
    assert 'id="weekStrip"' in html
    assert "function renderWeekStrip" in html
    assert "Nenhuma reunião agendada para esta data" in html
    assert "week-nav" in html and "week-day" in html
    assert "let meetActive = null;" in html


def test_meet_preview_device_selectors_and_join_without_media():
    # REA logged-in preview: Microphone/Câmera device selects (enumerateDevices)
    # and explicit "Entrar agora sem microfone e câmera" join fallback.
    from pathlib import Path

    html = (Path(__file__).parent.parent / "aios/dashboard/templates/_meet_app.html").read_text()
    assert 'id="devMic"' in html and 'id="devCam"' in html
    assert 'id="btnJoinNoMedia"' in html
    assert "function populateDeviceSelects" in html
    assert "function acquireLocalMedia" in html
    assert "await acquireLocalMedia({video: true, audio: true});" in html
    assert "populateDeviceSelects();" in html


def test_meet_preview_other_join_options():
    # REA logged-in preview: "Outras formas de entrar" with Google / copy link.
    from pathlib import Path

    html = (Path(__file__).parent.parent / "aios/dashboard/templates/_meet_app.html").read_text()
    assert 'id="otherJoin"' in html
    assert 'Outras formas de entrar' in html
    assert 'id="btnGoogleOther"' in html
    assert 'id="btnCopyOther"' in html


def test_meet_notifications_dialog_and_other_join_extras():
    # REA logged-in: notifications-permission dialog (Receive desktop
    # notifications from Meet / Not now / Allow notifications) and
    # "Agendar pelo calendário" in Other ways to join.
    from pathlib import Path

    html = (Path(__file__).parent.parent / "aios/dashboard/templates/_meet_app.html").read_text()
    assert 'id="notifDialog"' in html
    assert 'Receive desktop notifications from Meet' in html
    assert 'id="notifNo"' in html and 'id="notifYes"' in html
    assert "aios-meet-notif-acked" in html
    assert 'id="btnCalOther"' in html
    assert 'href="/dashboard/calendar"' in html


def test_meet_share_menu_google_parity():
    # REA Google Meet: present options "A tab / A window / Your entire screen";
    # tab shares tab audio by default; window/entire screen need an explicit
    # system-audio toggle; explicit Compartilhar confirm step.
    from pathlib import Path

    html = (Path(__file__).parent.parent / "aios/dashboard/templates/_meet_app.html").read_text()
    assert 'data-surface="browser">A aba</button>' in html
    assert 'data-surface="window">Uma janela</button>' in html
    assert 'data-surface="monitor">Sua tela inteira</button>' in html
    assert 'id="shareAudioLabel"' in html
    assert 'id="btnShareConfirm"' in html
    assert "state.pendingSurface = b.dataset.surface" in html
    assert "Também compartilhar áudio da aba" in html
    assert "Também compartilhar áudio do sistema" in html
    assert "if (b.dataset.surface === 'browser') { $('shareAudio').checked = true;" in html
    assert "else { $('shareAudio').checked = false; $('shareAudioLabelText').textContent = 'Também compartilhar áudio do sistema'; }" in html


async def _pixor_org_with_owner(test_db_session):
    from datetime import timedelta

    from aios.db.models import Organization, OrganizationMembership, User

    org = Organization(name="Pixor", slug="pixor")
    test_db_session.add(org)
    await test_db_session.commit()
    await test_db_session.refresh(org)
    owner = User(email="owner@pixor.test", hashed_password="x", org_id=org.id, role="admin")
    test_db_session.add(owner)
    await test_db_session.commit()
    await test_db_session.refresh(owner)
    test_db_session.add(OrganizationMembership(user_id=owner.id, org_id=org.id, role="owner"))
    await test_db_session.commit()
    return org, owner


@pytest.mark.asyncio
async def test_book_pixor_free_creates_request_for_pixor_org(test_db_session, test_org):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.db.models import ScheduleRequest
    from aios.main import app
    from sqlalchemy import select

    pixor, _owner = await _pixor_org_with_owner(test_db_session)
    fake_user = SimpleNamespace(id="u-other", email="c@other.test", name="Cliente", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        slot = _future_slot(days=3, hour=15) if "_future_slot" in globals() else None
        from datetime import UTC, datetime, timedelta

        start = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=3)).replace(hour=15, minute=0, second=0, microsecond=0)
        r = client.post("/api/meet/book-pixor", json={
            "start_iso": start.replace(tzinfo=UTC).astimezone(__import__("datetime").timezone(timedelta(hours=-3))).isoformat(),
            "duration_min": 30, "client_name": "Cliente X",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True, body
        req = (await test_db_session.execute(
            select(ScheduleRequest).where(ScheduleRequest.id == body["request_id"])
        )).scalars().first()
        assert req is not None and str(req.org_id) == str(pixor.id)
        assert (req.extra_data or {}).get("client_org_id") == str(test_org.id)
        assert (req.extra_data or {}).get("client_user_id") == "u-other"
        assert (req.extra_data or {}).get("meeting") is True
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)


@pytest.mark.asyncio
async def test_book_pixor_busy_returns_alternatives_and_pixor_user_forbidden(test_db_session, test_org):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.core import schedule_service as svc
    from aios.db.models import ScheduleRequest
    from aios.main import app
    from sqlalchemy import func, select

    pixor, owner = await _pixor_org_with_owner(test_db_session)
    start = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=4)).replace(hour=15, minute=0, second=0, microsecond=0)
    await svc.create_event(
        test_db_session, str(pixor.id), title="Blocker", start_at=start,
        end_at=start + timedelta(minutes=30), owner_user_id=owner.id,
    )
    await test_db_session.commit()

    fake_user = SimpleNamespace(id="u-other", email="c@other.test", name="Cliente", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        r = client.post("/api/meet/book-pixor", json={
            "start_iso": start.replace(tzinfo=UTC).astimezone(__import__("datetime").timezone(timedelta(hours=-3))).isoformat(),
            "duration_min": 30, "client_name": "Cliente X",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False and body["free"] is False, body
        assert body["alternatives"], body
        assert "Blocker" not in str(body)
        n = (await test_db_session.execute(
            select(func.count()).select_from(ScheduleRequest).where(ScheduleRequest.org_id == str(pixor.id))
        )).scalar_one()
        assert n == 0

        # pixor members cannot use book-pixor (they create links directly)
        pixor_user = SimpleNamespace(id=str(owner.id), email="owner@pixor.test", name="Owner", org_id=str(pixor.id))

        async def _pixor_user():
            return pixor_user

        async def _pixor_org_id():
            return str(pixor.id)

        app.dependency_overrides[get_current_user] = _pixor_user
        app.dependency_overrides[get_org_id] = _pixor_org_id
        r = client.post("/api/meet/book-pixor", json={
            "start_iso": (start + timedelta(days=1)).isoformat(), "duration_min": 30,
        })
        assert r.status_code == 403, r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)


@pytest.mark.asyncio
async def test_book_pixor_status_owner_requester_stranger(test_db_session, test_org):
    from datetime import UTC, datetime, timedelta, timezone
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.main import app

    pixor, _owner = await _pixor_org_with_owner(test_db_session)
    requester = SimpleNamespace(id="u-req", email="r@other.test", name="Req", org_id=str(test_org.id))

    async def _fake_user():
        return requester

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        start = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=6)).replace(hour=15, minute=0, second=0, microsecond=0)
        r = client.post("/api/meet/book-pixor", json={
            "start_iso": start.replace(tzinfo=UTC).astimezone(timezone(timedelta(hours=-3))).isoformat(),
            "duration_min": 30, "client_name": "Cliente X",
        })
        assert r.status_code == 200 and r.json()["ok"] is True, r.text
        rid = r.json()["request_id"]
        r = client.get(f"/api/meet/book-pixor/{rid}/status")
        assert r.status_code == 200 and r.json()["status"] == "proposed", r.text

        stranger = SimpleNamespace(id="u-stranger", email="s@other.test", name="S", org_id=str(test_org.id))

        async def _stranger():
            return stranger

        app.dependency_overrides[get_current_user] = _stranger
        r = client.get(f"/api/meet/book-pixor/{rid}/status")
        assert r.status_code == 404, r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)


@pytest.mark.asyncio
async def test_book_pixor_slots_endpoint(test_db_session, test_org):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.main import app

    await _pixor_org_with_owner(test_db_session)
    fake_user = SimpleNamespace(id="u-other", email="c@other.test", name="Cliente", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        r = client.get("/api/meet/book-pixor/slots?date=2026-12-21")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["date"] == "2026-12-21"
        assert isinstance(body["slots"], list) and body["slots"], body
        # 2026-12-21 is a Monday; first slot 08:00 BRT = 11:00Z
        assert body["slots"][0].endswith("11:00:00Z"), body["slots"][:3]
        r = client.get("/api/meet/book-pixor/slots?date=not-a-date")
        assert r.status_code == 422, r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)


@pytest.mark.asyncio
async def test_book_pixor_stamps_client_email_and_notes(test_db_session, test_org):
    from datetime import UTC, datetime, timedelta, timezone
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from aios.api.deps import get_current_user, get_org_id
    from aios.db.models import ScheduleRequest
    from aios.main import app
    from sqlalchemy import select

    pixor, _owner = await _pixor_org_with_owner(test_db_session)
    fake_user = SimpleNamespace(id="u-mail", email="c@other.test", name="Cliente", org_id=str(test_org.id))

    async def _fake_user():
        return fake_user

    async def _fake_org():
        return str(test_org.id)

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_org_id] = _fake_org
    try:
        client = TestClient(app, raise_server_exceptions=False)
        start = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7)).replace(hour=15, minute=0, second=0, microsecond=0)
        r = client.post("/api/meet/book-pixor", json={
            "start_iso": start.replace(tzinfo=UTC).isoformat(),
            "duration_min": 30, "client_name": "Cliente X",
            "client_email": "cliente@empresa.com", "notes": "quero demo",
        })
        assert r.status_code == 200 and r.json()["ok"] is True, r.text
        req = (await test_db_session.execute(
            select(ScheduleRequest).where(ScheduleRequest.id == r.json()["request_id"])
        )).scalars().first()
        assert (req.extra_data or {}).get("client_email") == "cliente@empresa.com"
        assert "quero demo" in (req.materials or "")
        r = client.post("/api/meet/book-pixor", json={
            "start_iso": (start + timedelta(days=1)).replace(tzinfo=UTC).isoformat(),
            "client_email": "sem-arroba",
        })
        assert r.status_code == 422, r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_org_id, None)
