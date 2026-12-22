from typing import Any

import httpx

import pytest

from aios.core.adapters.whatsapp_evolution import EvolutionWhatsAppAdapter, make_evolution_sender


def _base_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "recipient": "5511999999999",
        "org_id": "org-1",
        "approved": True,
        "text": "hello",
    }
    payload.update(overrides)
    return payload


async def test_missing_config_fails_closed():
    adapter = EvolutionWhatsAppAdapter(
        approved=True,
        server_url="",
        api_key="",
        sender=lambda **_: {"ok": True},
    )

    result = await adapter.execute(
        action="send_text",
        payload=_base_payload(),
        idempotency_key="idem-config",
    )

    assert result.ok is False
    assert result.status == "not_configured"
    assert "not_configured" in result.detail


async def test_missing_approval_fails_closed():
    adapter = EvolutionWhatsAppAdapter(
        approved=False,
        server_url="http://evolution:8080",
        api_key="test-key",
        sender=lambda **_: {"ok": True},
    )

    result = await adapter.execute(
        action="send_text",
        payload=_base_payload(approved=False),
        idempotency_key="idem-approval",
    )

    assert result.ok is False
    assert result.status == "denied"
    assert "approval" in result.detail.lower()


async def test_approved_injected_sender_returns_ok_and_audit_called():
    events: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []

    def sender(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"provider_message_id": "msg-1"}

    adapter = EvolutionWhatsAppAdapter(
        approved=True,
        server_url="http://evolution:8080",
        api_key="test-key",
        sender=sender,
        audit_callback=events.append,
    )

    result = await adapter.execute(
        action="send_text",
        payload=_base_payload(),
        idempotency_key="idem-ok",
    )

    assert result.ok is True
    assert result.status == "ok"
    assert result.adapter == "whatsapp_evolution"
    assert result.idempotency_key == "idem-ok"
    assert len(calls) == 1
    assert calls[0]["recipient"] == "5511999999999"
    assert calls[0]["org_id"] == "org-1"
    assert any(e.get("event") == "whatsapp_evolution.start" for e in events)
    assert any(e.get("event") == "whatsapp_evolution.result" and e.get("ok") is True for e in events)


async def test_idempotency_required():
    adapter = EvolutionWhatsAppAdapter(
        approved=True,
        server_url="http://evolution:8080",
        api_key="test-key",
        sender=lambda **_: {"ok": True},
    )

    result = await adapter.execute(
        action="send_text",
        payload=_base_payload(),
        idempotency_key="",
    )

    assert result.ok is False
    assert "idempotency_key required" in result.detail


class _FakeResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {"ok": True}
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
            return _FakeResponse(200, {"messages": [{"key": {"id": "wamid.1"}}]})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)


async def test_make_evolution_sender_ok(monkeypatch):
    calls: list[tuple] = []

    def handler(url, kw):
        calls.append((url, kw))

    _install_fake_client(monkeypatch, handler)
    sender = make_evolution_sender(server_url="http://evolution:8080", api_key="k", instance="pixor")

    result = await sender(
        action="send_text",
        payload={"recipient": "5511", "text": "oi"},
        idempotency_key="idem-real",
        recipient="5511",
        org_id="org-1",
    )

    assert result["ok"] is True
    url, kw = calls[0]
    assert url == "http://evolution:8080/message/sendText/pixor"
    assert kw["json"] == {"number": "5511", "textMessage": {"text": "oi"}}
    assert kw["headers"]["apikey"] == "k"


async def test_make_evolution_sender_retries_then_ok(monkeypatch):
    attempts = {"n": 0}

    def handler(url, kw):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("boom")

    _install_fake_client(monkeypatch, handler)
    sender = make_evolution_sender(server_url="http://evolution:8080", api_key="k", retries=2)

    result = await sender(
        action="send_text",
        payload={"recipient": "5511", "text": "oi"},
        idempotency_key="idem-real-retry",
        recipient="5511",
        org_id="org-1",
    )

    assert result["ok"] is True
    assert attempts["n"] == 2


async def test_make_evolution_sender_denies_missing_text():
    sender = make_evolution_sender(server_url="http://evolution:8080", api_key="k")

    result = await sender(
        action="send_text",
        payload={"recipient": "5511", "text": ""},
        idempotency_key="idem-real-denied",
        recipient="5511",
        org_id="org-1",
    )

    assert result["ok"] is False
    assert result["status"] == "denied"
