"""Native AIOS calendar execution adapter. Fail-closed, injectable client.

Replaces the Google Calendar and Cal.com adapters (retired): scheduling
truth lives in aios.core.schedule_service. Agent-facing booking goes
through the calendar_*/cal_booking tools; this adapter keeps the
business-execution registry contract (availability/create/reschedule/
cancel, idempotency_key + approval required for booking changes) for
workflow-driven execution. A real sync client backed by schedule_service
can be injected via `client`; without one the adapter denies fail-closed.
"""
from __future__ import annotations

from typing import Any

from aios.core.business_execution import ExecutionResult

_BOOKING_CHANGES = frozenset({"create", "reschedule", "cancel"})
_ACTIONS = frozenset({"availability", *_BOOKING_CHANGES})


def _booking_approved(payload: dict[str, Any]) -> bool:
    if payload.get("approved") is True:
        return True
    approval_id = str(payload.get("approval_id") or "").strip()
    if approval_id:
        return True
    approval = payload.get("approval")
    return isinstance(approval, dict) and bool(approval.get("approved") or approval.get("id"))


class NativeCalendarAdapter:
    """ExecutionAdapter-compatible native calendar adapter.

    Config: an injected `client` exposing availability/create/reschedule/
    cancel(payload, idempotency_key). Booking changes require
    idempotency_key + approval, same as the retired adapters.
    """

    name = "calendar_native"

    def __init__(
        self,
        *,
        client: Any = None,
        approved: bool = True,
    ) -> None:
        self.client = client
        self._approved = bool(approved)

    @property
    def configured(self) -> bool:
        return self.client is not None

    @property
    def approved(self) -> bool:
        return bool(self._approved) and self.configured

    def health_check(self) -> dict[str, Any]:
        if not self.configured:
            return {"ok": False, "status": "not_configured", "reason": "client required"}
        if not self.approved:
            return {"ok": False, "status": "denied", "reason": "calendar_native not approved"}
        return {"ok": True, "status": "ok", "reason": None}

    def _deny(self, action: str, idempotency_key: str, reason: str) -> ExecutionResult:
        return ExecutionResult(
            ok=False,
            adapter=self.name,
            action=action,
            idempotency_key=idempotency_key,
            status="denied",
            detail=reason,
        )

    def execute(
        self,
        *,
        action: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> ExecutionResult:
        action_name = str(action or "").strip()
        key = str(idempotency_key or "").strip()
        data = dict(payload or {})

        if not self.configured:
            return self._deny(action_name, key, "not configured: client required")
        if action_name not in _ACTIONS:
            return self._deny(action_name, key, f"unsupported action: {action_name}")

        if action_name in _BOOKING_CHANGES:
            if not key:
                return self._deny(action_name, key, "idempotency_key required for booking changes")
            if not _booking_approved(data):
                return self._deny(action_name, key, "approval required for external booking changes")

        handler = getattr(self.client, action_name, None)
        if not callable(handler):
            return self._deny(action_name, key, f"client missing action: {action_name}")
        try:
            result = handler(payload=data, idempotency_key=key)
        except Exception as exc:
            return ExecutionResult(
                ok=False,
                adapter=self.name,
                action=action_name,
                idempotency_key=key,
                status="error",
                detail=str(exc),
            )

        if isinstance(result, ExecutionResult):
            return result
        if isinstance(result, dict):
            return ExecutionResult(
                ok=bool(result.get("ok", True)),
                adapter=self.name,
                action=action_name,
                idempotency_key=key,
                status=str(result.get("status") or "ok"),
                detail=str(result.get("detail") or ""),
                data=dict(result.get("data") or result),
            )
        return ExecutionResult(
            ok=True,
            adapter=self.name,
            action=action_name,
            idempotency_key=key,
            status="ok",
            data={"result": result},
        )
