from typing import Any

import httpx

import pytest

from aios.core.adapters.email_resend import ResendEmailAdapter, make_resend_sender
from aios.core.business_execution import ExecutionDenied


def _cfg() -> dict[str, str]:
    return {"RESEND_API_KEY": "test-key", "from": "noreply@example.com"}


def _payload(**overrides: Any) -> dict[str, Any]:
    base = {
        "to": "user@example.com",
        "subject": "Hello",
        "body": "Hi there",
    }
    base.update(overrides)
    return base


async def test_missing_config_fails_closed_not_configured():
    adapter = ResendEmailAdapter(approved=True, config={}, sender=lambda **_: {"id": "msg"})
    with pytest.raises(ExecutionDenied, match="not_configured"):
        await adapter.execute(
            action="send_email",
            payload=_payload(),
            idempotency_key="idem-cfg",
        )


async def test_missing_approval_fails_closed():
    adapter = ResendEmailAdapter(approved=False, config=_cfg(), sender=lambda **_: {"id": "msg"})
    with pytest.raises(ExecutionDenied, match="approval|hitl"):
        await adapter.execute(
            action="send_email",
            payload=_payload(),
            idempotency_key="idem-approval",
        )


async def test_idempotency_required():
    adapter = ResendEmailAdapter(approved=True, config=_cfg(), sender=lambda **_: {"id": "msg"})
    with pytest.raises(ExecutionDenied, match="idempotency_key required"):
        await adapter.execute(
            action="send_email",
            payload=_payload(),
            idempotency_key="",
        )


async def test_approved_sandbox_sender_ok_and_audit():
    calls: list[dict[str, Any]] = []

    def sender(**kwargs: Any) -> dict[str, Any]:
        calls.append(dict(kwargs))
        return {"id": "sandbox-msg-1"}

    adapter = ResendEmailAdapter(approved=True, config=_cfg(), sender=sender)
    result = await adapter.execute(
        action="send_email",
        payload=_payload(),
        idempotency_key="idem-ok",
    )

    assert result.ok is True
    assert result.adapter == "email_resend"
    assert result.action == "send_email"
    assert result.idempotency_key == "idem-ok"
    assert len(calls) == 1
    assert calls[0]["payload"]["to"] == "user@example.com"
    assert calls[0]["idempotency_key"] == "idem-ok"

    # Audit record present on adapter and/or result.
    audit_records = list(getattr(adapter, "audit", []) or [])
    result_audit = result.data.get("audit") if isinstance(result.data, dict) else None
    assert audit_records or result_audit
    audit_blob = str(audit_records) + str(result_audit)
    assert "send_email" in audit_blob
    assert "idem-ok" in audit_blob


class _FakeResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {"id": "email-1"}
        self.text = "{}"

    def json(self):
        return self._payload


def _install_fake_client(monkeypatch, handler):
    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kw):
            handler(url, kw)
            return _FakeResponse(200, {"id": "email-1"})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)


async def test_make_resend_sender_ok(monkeypatch):
    calls: list[tuple] = []

    def handler(url, kw):
        calls.append((url, kw))

    _install_fake_client(monkeypatch, handler)
    sender = make_resend_sender(api_key="rk-test", from_email="noreply@example.com")

    result = await sender(
        action="send_email",
        payload={"to": "user@example.com", "subject": "Hello", "body": "Hi"},
        idempotency_key="idem-resend-1",
    )

    assert result.get("id") == "email-1"
    url, kw = calls[0]
    assert url == "https://api.resend.com/emails"
    assert kw["headers"]["Authorization"] == "Bearer rk-test"
    assert kw["json"]["to"] == ["user@example.com"]
    assert kw["json"]["subject"] == "Hello"
    assert kw["json"]["text"] == "Hi"


async def test_make_resend_sender_retries_then_ok(monkeypatch):
    attempts = {"n": 0}

    def handler(url, kw):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("boom")

    _install_fake_client(monkeypatch, handler)
    sender = make_resend_sender(api_key="rk-test", from_email="noreply@example.com", retries=2)

    result = await sender(
        action="send_email",
        payload={"to": "user@example.com", "subject": "Hello", "body": "Hi"},
        idempotency_key="idem-resend-2",
    )

    assert result.get("id") == "email-1"
    assert attempts["n"] == 2


async def test_make_resend_sender_denies_missing_body():
    sender = make_resend_sender(api_key="rk-test", from_email="noreply@example.com")

    result = await sender(
        action="send_email",
        payload={"to": "user@example.com", "subject": "Hello", "body": ""},
        idempotency_key="idem-resend-3",
    )

    assert result["ok"] is False
    assert result["status"] == "denied"
