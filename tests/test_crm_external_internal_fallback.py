"""External CRM tools (hubspot/pipedrive/rdstation) without a credential
must operate on the AIOS internal CRM instead of erroring "token ausente"
and losing the lead (2026-12-11). With a token, the external path is
unchanged and the internal fallback must not fire."""

import json

import pytest

import aios.tools.crm_internal_fallback as fb
from aios.tools.hubspot import HubSpotTool
from aios.tools.pipedrive import PipedriveTool
from aios.tools.rdstation import RDStationTool


def _tool(cls):
    t = cls()
    t._org_id = "org-1"
    return t


@pytest.mark.asyncio
async def test_hubspot_without_token_uses_internal_crm(monkeypatch):
    calls = []

    async def _upsert(org_id, email, name="", source=""):
        calls.append((org_id, email, name, source))
        return {"ok": True, "id": "c1", "created": True}

    monkeypatch.setattr(fb, "internal_upsert_contact", _upsert)
    out = await _tool(HubSpotTool).run(action="create_contact", email="a@b.com", name="Ana")
    assert out["ok"] is True and out["status"] == 201
    assert calls == [("org-1", "a@b.com", "Ana", "hubspot")]


@pytest.mark.asyncio
async def test_hubspot_search_without_token_uses_internal_crm(monkeypatch):
    async def _search(org_id, email):
        return {"id": "c9", "email": email, "name": "Ana"}

    monkeypatch.setattr(fb, "internal_search_contact", _search)
    out = await _tool(HubSpotTool).run(action="search_contact", email="a@b.com")
    assert out["ok"] is True
    assert json.loads(out["body"])["results"][0]["id"] == "c9"


@pytest.mark.asyncio
async def test_pipedrive_create_deal_without_token_uses_internal_crm(monkeypatch):
    calls = []

    async def _create(org_id, name="", email="", value=0, stage="prospection", source="", agent_id=None, **_kw):
        calls.append((org_id, name, email, value, source))
        return {"ok": True, "id": "d1", "stage": stage}

    monkeypatch.setattr(fb, "internal_create_deal", _create)
    out = await _tool(PipedriveTool).run(action="create_deal", name="Deal A", email="a@b.com", value=5000)
    assert out["ok"] is True and out["status"] == 201
    assert calls == [("org-1", "Deal A", "a@b.com", 5000, "pipedrive")]


@pytest.mark.asyncio
async def test_rdstation_update_lead_without_token_uses_internal_crm(monkeypatch):
    calls = []

    async def _update(org_id, email, name="", stage="", agent_id=None, **_kw):
        calls.append((org_id, email, name, stage))
        return {"ok": True, "id": "d2", "stage": stage or "prospection"}

    monkeypatch.setattr(fb, "internal_update_deal_by_email", _update)
    out = await _tool(RDStationTool).run(action="update_lead", email="a@b.com", name="Ana")
    assert out["ok"] is True
    assert calls == [("org-1", "a@b.com", "Ana", "")]


@pytest.mark.asyncio
async def test_hubspot_with_token_stays_external(monkeypatch):
    """Credential present -> external API path, internal fallback unused."""
    called = []

    async def _upsert(*a, **kw):
        called.append(a)
        return {"ok": True, "id": "should-not-happen"}

    monkeypatch.setattr(fb, "internal_upsert_contact", _upsert)

    class _Resp:
        status_code = 201
        text = '{"id":"ext1"}'

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            return _Resp()

    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: _Client())
    out = await _tool(HubSpotTool).run(action="create_contact", email="a@b.com", name="Ana", api_key="tok-ext")
    assert out["ok"] is True and out["status"] == 201
    assert called == []


@pytest.mark.asyncio
async def test_cal_booking_without_calcom_records_internal(monkeypatch):
    """No Cal.com key: book records follow-up+activity on the internal
    deal instead of erroring and losing the booking request."""
    import aios.tools.crm_internal_fallback as fb
    from aios.config import settings
    from aios.tools.cal_booking import CalBookingTool

    monkeypatch.setattr(settings, "calcom_api_key", "")
    calls = []

    async def _sched(org_id, when_iso="", title="", email="", name="", deal_id="", agent_id=None, **_kw):
        calls.append((org_id, when_iso, title, email, name))
        return {"ok": True, "id": "ev1", "deal_id": "d9", "next_follow_up": when_iso}

    monkeypatch.setattr(fb, "internal_schedule_on_deal", _sched)
    t = CalBookingTool()
    t._org_id = "org-1"
    out = await t.run(action="book", start="2026-12-12T14:00:00Z",
                      attendee_name="Ana", attendee_email="a@b.com")
    assert out["ok"] is True and out["provider"] == "aios_internal"
    assert out["uid"] == "internal-d9"
    assert calls == [("org-1", "2026-12-12T14:00:00Z", "Reunião agendada", "a@b.com", "Ana")]

    out = await t.run(action="cancel", booking_uid="internal-d9")
    assert out["ok"] is True and out["cancelled"] == "internal-d9"


@pytest.mark.asyncio
async def test_calendar_create_without_google_records_internal(monkeypatch):
    """No Google credential: event lands on the internal CRM deal instead
    of erroring (booking request must not be lost)."""
    import aios.tools.calendar as cal
    import aios.tools.crm_internal_fallback as fb
    from aios.tools.calendar import CalendarTool

    async def _no_google(org_id=""):
        return None, "primary", "not configured"

    monkeypatch.setattr(cal, "_resolve_google", _no_google)
    calls = []

    async def _sched(org_id, when_iso="", title="", email="", name="", deal_id="", agent_id=None, **_kw):
        calls.append((org_id, when_iso, title, email))
        return {"ok": True, "id": "ev9", "deal_id": "d9", "next_follow_up": when_iso}

    monkeypatch.setattr(fb, "internal_schedule_on_deal", _sched)
    t = CalendarTool()
    t._org_id = "org-1"
    out = await t.run(title="Demo", datetime_iso="2026-12-12T14:00:00", attendee_email="a@b.com")
    assert out["ok"] is True and out["provider"] == "aios_internal" and out["event_id"] == "ev9"
    assert calls == [("org-1", "2026-12-12T14:00:00+00:00", "Demo", "a@b.com")]


@pytest.mark.asyncio
async def test_cal_booking_external_failure_falls_back_internal(monkeypatch):
    """Cal.com primary; on API failure the booking is still recorded
    internally instead of lost."""
    import aios.tools.cal_booking as cb
    import aios.tools.crm_internal_fallback as fb
    from aios.config import settings
    from aios.tools.cal_booking import CalBookingTool

    monkeypatch.setattr(settings, "calcom_api_key", "test-key")
    monkeypatch.setattr(settings, "calcom_event_type_id", 7)

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(cb, "_client", lambda: _Client())

    async def _post(client, path, payload):
        return {"status": 500, "data": {"error": "boom"}}

    monkeypatch.setattr(cb, "_post", _post)
    calls = []

    async def _sched(org_id, when_iso="", title="", email="", name="", deal_id="", agent_id=None, **_kw):
        calls.append((org_id, when_iso, email))
        return {"ok": True, "id": "ev1", "deal_id": "d9", "next_follow_up": when_iso}

    monkeypatch.setattr(fb, "internal_schedule_on_deal", _sched)
    t = CalBookingTool()
    t._org_id = "org-1"
    out = await t.run(action="book", start="2026-12-12T14:00:00Z",
                      attendee_name="Ana", attendee_email="a@b.com")
    assert out["ok"] is True and out["provider"] == "aios_internal" and out["uid"] == "internal-d9"
    assert calls == [("org-1", "2026-12-12T14:00:00Z", "a@b.com")]


@pytest.mark.asyncio
async def test_calendar_google_failure_falls_back_internal(monkeypatch):
    """Google primary; on API failure the event is recorded internally."""
    import aios.tools.calendar as cal
    import aios.tools.crm_internal_fallback as fb
    from aios.tools.calendar import CalendarTool

    async def _resolve(org_id=""):
        return {"tok": 1}, "primary", ""

    monkeypatch.setattr(cal, "_resolve_google", _resolve)

    class _Boom:
        def events(self):
            raise RuntimeError("google down")

    monkeypatch.setattr(cal, "_service", lambda creds: _Boom())
    calls = []

    async def _sched(org_id, when_iso="", title="", email="", name="", deal_id="", agent_id=None, **_kw):
        calls.append((org_id, when_iso, title, email))
        return {"ok": True, "id": "ev9", "deal_id": "d9", "next_follow_up": when_iso}

    monkeypatch.setattr(fb, "internal_schedule_on_deal", _sched)
    t = CalendarTool()
    t._org_id = "org-1"
    out = await t.run(title="Demo", datetime_iso="2026-12-12T14:00:00", attendee_email="a@b.com")
    assert out["ok"] is True and out["provider"] == "aios_internal" and out["event_id"] == "ev9"
    assert calls == [("org-1", "2026-12-12T14:00:00+00:00", "Demo", "a@b.com")]
