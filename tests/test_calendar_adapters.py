"""Calendar execution adapter skeletons: fail-closed, HITL for booking changes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from aios.core.adapters.calendar_calcom import CalComAdapter
from aios.core.adapters.calendar_google import GoogleCalendarAdapter


@dataclass
class FakeCalendarClient:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def _record(self, action: str, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        self.calls.append(
            {"action": action, "payload": dict(payload), "idempotency_key": idempotency_key}
        )
        return {"ok": True, "status": "ok", "data": {"action": action}}

    def availability(self, *, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        return self._record("availability", payload, idempotency_key)

    def create(self, *, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        return self._record("create", payload, idempotency_key)

    def reschedule(self, *, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        return self._record("reschedule", payload, idempotency_key)

    def cancel(self, *, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        return self._record("cancel", payload, idempotency_key)


def _google(*, configured: bool, client: Any = None, approved: bool = True) -> GoogleCalendarAdapter:
    kwargs: dict[str, Any] = {"client": client, "approved": approved}
    if configured:
        kwargs.update(credentials={"type": "service_account"}, calendar_id="primary")
    return GoogleCalendarAdapter(**kwargs)


def _calcom(*, configured: bool, client: Any = None, approved: bool = True) -> CalComAdapter:
    kwargs: dict[str, Any] = {"client": client, "approved": approved}
    if configured:
        kwargs.update(api_key="cal_test", event_type="intro", webhook_secret="whsec_test")
    return CalComAdapter(**kwargs)


ADAPTER_CASES = [
    pytest.param(_google, "google_calendar", id="google"),
    pytest.param(_calcom, "calcom", id="calcom"),
]


@pytest.mark.parametrize(("factory", "name"), ADAPTER_CASES)
def test_missing_config_fail_closed(factory, name):
    adapter = factory(configured=False, client=FakeCalendarClient())
    result = adapter.execute(
        action="availability",
        payload={"date": "2026-12-01"},
        idempotency_key="idem-missing-config",
    )
    assert result.ok is False
    assert result.adapter == name
    assert result.status == "denied"
    assert "not configured" in result.detail.lower()
    assert adapter.configured is False


@pytest.mark.parametrize(("factory", "name"), ADAPTER_CASES)
@pytest.mark.parametrize("action", ["create", "cancel"])
def test_booking_changes_require_approval(factory, name, action):
    client = FakeCalendarClient()
    adapter = factory(configured=True, client=client)
    result = adapter.execute(
        action=action,
        payload={"start": "2026-12-01T10:00:00Z"},
        idempotency_key=f"idem-{action}-no-approval",
    )
    assert result.ok is False
    assert result.adapter == name
    assert result.status == "denied"
    assert "approval" in result.detail.lower()
    assert client.calls == []


@pytest.mark.parametrize(("factory", "name"), ADAPTER_CASES)
def test_sandbox_injected_client_ok(factory, name):
    client = FakeCalendarClient()
    adapter = factory(configured=True, client=client)

    availability = adapter.execute(
        action="availability",
        payload={"date": "2026-12-01"},
        idempotency_key="idem-avail",
    )
    assert availability.ok is True
    assert availability.adapter == name
    assert availability.status == "ok"

    create = adapter.execute(
        action="create",
        payload={"start": "2026-12-01T10:00:00Z", "approved": True},
        idempotency_key="idem-create-approved",
    )
    assert create.ok is True
    assert create.adapter == name
    assert create.status == "ok"
    assert client.calls[0]["action"] == "availability"
    assert client.calls[1]["action"] == "create"
    assert client.calls[1]["idempotency_key"] == "idem-create-approved"


import httpx

from aios.core.adapters.calendar_calcom import CalComAdapter, make_calcom_client


def test_make_calcom_client_availability_ok(monkeypatch):
    state = {"calls": []}

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        def request(self, method, url, **kw):
            state["calls"].append((method, url, kw))
            return httpx.Response(200, json={"data": {"slots": []}})

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    client = make_calcom_client(api_key="cal-key", event_type="intro", webhook_secret="whsec", retries=2)

    result = client.availability(payload={"event_type_id": "intro", "start": "2026-12-01T08:00:00Z", "end": "2026-12-01T18:00:00Z"}, idempotency_key="idem-cal-avail")

    assert result["ok"] is True
    method, url, kw = state["calls"][0]
    assert method == "GET"
    assert url == "https://cal.com/v2/slots"
    assert kw["params"]["eventTypeId"] == "intro"


def test_make_calcom_client_create_ok(monkeypatch):
    state = {"calls": []}

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        def request(self, method, url, **kw):
            state["calls"].append((method, url, kw))
            return httpx.Response(201, json={"data": {"uid": "bk-1"}})

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    client = make_calcom_client(api_key="cal-key", event_type="intro", webhook_secret="whsec", retries=2)

    result = client.create(
        payload={"event_type_id": "intro", "start": "2026-12-01T10:00:00Z", "attendee": {"name": "Lead", "email": "l@x.com"}},
        idempotency_key="idem-cal-book",
    )

    assert result["ok"] is True
    method, url, kw = state["calls"][0]
    assert method == "POST"
    assert url == "https://cal.com/v2/bookings"
    assert kw["json"]["eventTypeId"] == "intro"


def test_make_calcom_client_cancel_denies_missing_uid():
    client = make_calcom_client(api_key="cal-key", event_type="intro", webhook_secret="whsec", retries=2)

    result = client.cancel(payload={}, idempotency_key="idem-cal-cancel")

    assert result["ok"] is False
    assert result["status"] == "denied"


def test_real_calcom_client_has_no_reschedule():
    client = make_calcom_client(api_key="cal-key", event_type="intro", webhook_secret="whsec", retries=2)

    assert not hasattr(client, "reschedule")


def test_real_calcom_client_unapproved_denies():
    client = make_calcom_client(api_key="cal-key", event_type="intro", webhook_secret="whsec", retries=2)

    adapter = CalComAdapter(
        api_key="cal-key",
        event_type="intro",
        webhook_secret="whsec",
        client=client,
        approved=False,
    )
    result = adapter.execute(action="availability", payload={"date": "2026-12-01"}, idempotency_key="idem-cal-no-approv")
    assert result.ok is False
    assert result.status == "denied"
