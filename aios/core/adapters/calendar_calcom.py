"""Cal.com execution adapter skeleton. Fail-closed, no real creds/network."""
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


class CalComAdapter:
    """ExecutionAdapter-compatible Cal.com skeleton.

    Config required: api_key + event_type + webhook_secret. Inject `client` for sandbox/tests.
    Booking changes (create/reschedule/cancel) require idempotency_key + approval.
    """

    name = "calcom"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        event_type: str | None = None,
        webhook_secret: str | None = None,
        client: Any = None,
        approved: bool = True,
    ) -> None:
        self.api_key = str(api_key or "").strip() or None
        self.event_type = str(event_type or "").strip() or None
        self.webhook_secret = str(webhook_secret or "").strip() or None
        self.client = client
        self._approved = bool(approved)

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.event_type and self.webhook_secret)

    def health_check(self) -> dict[str, Any]:
        """Batch 5.1 health: fail-closed config probe. No network."""
        if not self.configured:
            return {"ok": False, "status": "not_configured", "reason": "api_key/event_type/webhook_secret required"}
        if not self.approved:
            return {"ok": False, "status": "denied", "reason": "calendar_calcom not approved"}
        return {"ok": True, "status": "ok", "reason": None}

    @property
    def approved(self) -> bool:
        return bool(self._approved) and self.configured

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
            return self._deny(
                action_name, key, "not configured: api_key/event_type/webhook_secret required"
            )
        if action_name not in _ACTIONS:
            return self._deny(action_name, key, f"unsupported action: {action_name}")

        if action_name in _BOOKING_CHANGES:
            if not key:
                return self._deny(action_name, key, "idempotency_key required for booking changes")
            if not _booking_approved(data):
                return self._deny(action_name, key, "approval required for external booking changes")

        if self.client is None:
            return self._deny(action_name, key, "not configured: client unavailable")

        try:
            handler = getattr(self.client, action_name, None)
            if not callable(handler):
                return self._deny(action_name, key, f"client missing action: {action_name}")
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


def make_calcom_client(
    *,
    api_key: str,
    event_type: str | None = None,
    webhook_secret: str | None = None,
    retries: int = 2,
    api_url: str = "https://cal.com",
) -> Any:
    """Real Cal.com HTTP client (Batch 5.1). Retry bounded; fail closed.

    Mirrors the actions the adapter allows: availability (GET /v2/slots),
    create (POST /v2/bookings), cancel (POST /v2/bookings/{uid}/cancel).
    Reschedule is not implemented by this real client (denied at execution).
    """

    import time as _time

    import httpx as _httpx

    base = str(api_url or "https://cal.com").rstrip("/")

    class _RealCalComClient:
        def _request(self, method: str, path: str, payload: dict | None = None, params: dict | None = None) -> dict:
            attempt = 0
            while True:
                try:
                    with _httpx.Client(timeout=20.0) as client:
                        r = client.request(
                            method,
                            f"{base}{path}",
                            headers={
                                "Authorization": f"Bearer {str(api_key or '')}",
                                "Content-Type": "application/json",
                            },
                            params=params or {},
                            json=payload or {},
                        )
                    if r.status_code in (200, 201, 204):
                        try:
                            return {"ok": True, "status": "ok", "data": r.json()}
                        except Exception:
                            return {"ok": True, "status": "ok", "data": {"raw": str(r.text)[:200]}}
                    return {"ok": False, "status": r.status_code, "error": str(r.text)[:500]}
                except Exception as exc:
                    attempt += 1
                    if attempt > retries:
                        return {"ok": False, "status": "error", "error": str(exc)}
                    _time.sleep(0.5 * (2 ** (attempt - 1)))

        def availability(self, *, payload: dict[str, Any], idempotency_key: str) -> dict:
            p = dict(payload or {})
            et = str(p.get("event_type_id") or p.get("eventTypeId") or event_type or "")
            start = str(p.get("start") or p.get("startDate") or "")
            end = str(p.get("end") or p.get("endDate") or "")
            if not et or not start or not end:
                return {"ok": False, "status": "denied", "error": "availability requires event_type_id/start/end"}
            return self._request(
                "GET",
                "/v2/slots",
                params={"eventTypeId": et, "start": start, "end": end, "timeZone": str(p.get("timeZone") or "America/Sao_Paulo")},
            )

        def create(self, *, payload: dict[str, Any], idempotency_key: str) -> dict:
            p = dict(payload or {})
            et = str(p.get("event_type_id") or p.get("eventTypeId") or event_type or "")
            start = str(p.get("start") or "")
            if not et or not start:
                return {"ok": False, "status": "denied", "error": "create requires event_type_id/start"}
            body: dict[str, Any] = {
                "eventTypeId": et,
                "start": start,
                "metadata": {"source": "aios-execution-adapter"},
            }
            attendee = p.get("attendee")
            if isinstance(attendee, dict):
                body["attendee"] = attendee
            return self._request("POST", "/v2/bookings", payload=body)

        def cancel(self, *, payload: dict[str, Any], idempotency_key: str) -> dict:
            p = dict(payload or {})
            uid = str(p.get("booking_uid") or p.get("uid") or p.get("bookingId") or "")
            if not uid:
                return {"ok": False, "status": "denied", "error": "cancel requires booking_uid"}
            return self._request("POST", f"/v2/bookings/{uid}/cancel", payload={"cancellationReason": str(p.get("cancellation_reason") or "cancelado")})

    return _RealCalComClient()
