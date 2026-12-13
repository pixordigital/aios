"""Native calendar execution adapter: fail-closed, HITL for booking changes.

Google Calendar and Cal.com adapters retired; scheduling truth is
aios.core.schedule_service behind the calendar_*/cal_booking tools.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from aios.core.adapters.calendar_native import NativeCalendarAdapter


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


def _native(*, configured: bool, client: Any = None, approved: bool = True) -> NativeCalendarAdapter:
    return NativeCalendarAdapter(client=client if configured else None, approved=approved)


def test_missing_client_fail_closed():
    adapter = _native(configured=False, client=FakeCalendarClient())
    result = adapter.execute(
        action="availability",
        payload={"date": "2026-12-01"},
        idempotency_key="idem-missing-config",
    )
    assert result.ok is False
    assert result.adapter == "calendar_native"
    assert result.status == "denied"
    assert "not configured" in result.detail.lower()
    assert adapter.configured is False


@pytest.mark.parametrize("action", ["create", "cancel"])
def test_booking_changes_require_approval(action):
    client = FakeCalendarClient()
    adapter = _native(configured=True, client=client)
    result = adapter.execute(
        action=action,
        payload={"start": "2026-12-01T10:00:00Z"},
        idempotency_key=f"idem-{action}-no-approval",
    )
    assert result.ok is False
    assert result.adapter == "calendar_native"
    assert result.status == "denied"
    assert "approval" in result.detail.lower()
    assert client.calls == []


def test_booking_changes_require_idempotency_key():
    adapter = _native(configured=True, client=FakeCalendarClient())
    result = adapter.execute(
        action="create",
        payload={"start": "2026-12-01T10:00:00Z", "approved": True},
        idempotency_key="",
    )
    assert result.ok is False
    assert "idempotency_key required" in result.detail.lower()


def test_sandbox_injected_client_ok():
    client = FakeCalendarClient()
    adapter = _native(configured=True, client=client)

    availability = adapter.execute(
        action="availability",
        payload={"date": "2026-12-01"},
        idempotency_key="idem-avail",
    )
    assert availability.ok is True
    assert availability.adapter == "calendar_native"
    assert availability.status == "ok"

    create = adapter.execute(
        action="create",
        payload={"start": "2026-12-01T10:00:00Z", "approved": True},
        idempotency_key="idem-create-approved",
    )
    assert create.ok is True
    assert create.adapter == "calendar_native"
    assert create.status == "ok"
    assert client.calls[0]["action"] == "availability"
    assert client.calls[1]["action"] == "create"
    assert client.calls[1]["idempotency_key"] == "idem-create-approved"


def test_unsupported_action_denied():
    adapter = _native(configured=True, client=FakeCalendarClient())
    result = adapter.execute(action="teleport", payload={}, idempotency_key="idem-x")
    assert result.ok is False
    assert result.status == "denied"
    assert "unsupported action" in result.detail.lower()
