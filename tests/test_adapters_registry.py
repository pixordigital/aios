from __future__ import annotations

from types import SimpleNamespace

import pytest

from aios.core.adapters.registry import build_business_execution_registry
from aios.core.business_execution import ExecutionDenied


EXPECTED_ADAPTERS = {
    "whatsapp_evolution",
    "email_resend",
    "calendar_native",
    "fulfillment_service",
    "billing_stripe",
    "accounting_erp",
    "fiscal_provider",
    "contract_esign",
    "payroll_provider",
    "tax_fiscal",
}


async def test_default_registry_registered_but_not_approved():
    registry = build_business_execution_registry()

    for name in EXPECTED_ADAPTERS:
        adapter = registry.get(name)
        assert adapter is not None, f"missing adapter: {name}"
        assert getattr(adapter, "approved", False) is False, f"{name} should be unapproved by default"

    # crm_internal retired from the registry (CRM writes go via crm_service).
    assert registry.get("crm_internal") is None

    with pytest.raises(ExecutionDenied, match="adapter not approved"):
        await registry.execute(
            adapter="email_resend",
            action="send_email",
            payload={"to": "a@b.test", "subject": "hi", "body": "hello"},
            idempotency_key="idem-default-denied",
        )


async def test_sandbox_sender_and_approved_allows_execute():
    sent: list[dict] = []

    def sandbox_sender(*, action, payload, idempotency_key):
        sent.append({"action": action, "payload": payload, "idempotency_key": idempotency_key})
        return {"id": "sandbox-msg-1"}

    registry = build_business_execution_registry(
        approved_adapters=["email_resend"],
        sandbox_senders={"email_resend": sandbox_sender},
    )

    adapter = registry.get("email_resend")
    assert adapter is not None
    assert adapter.approved is True

    result = await registry.execute(
        adapter="email_resend",
        action="send_email",
        payload={"to": "user@example.test", "subject": "Sandbox", "body": "hello"},
        idempotency_key="idem-sandbox-ok",
    )

    assert result.ok is True
    assert result.adapter == "email_resend"
    assert result.status == "ok"
    assert len(sent) == 1
    assert sent[0]["idempotency_key"] == "idem-sandbox-ok"


async def test_native_present_as_primary_calendar():
    registry = build_business_execution_registry()

    cal = registry.get("calendar_native")
    assert cal is not None
    assert cal.name == "calendar_native"
    assert "native" in cal.__class__.__name__.lower()

    # Google Calendar and Cal.com adapters retired.
    assert registry.get("calendar_google") is None
    assert registry.get("calendar_calcom") is None


async def test_typed_settings_csv_approves_only_with_config():
    sent: list[dict] = []
    settings = SimpleNamespace(
        execution_approved_adapters="email_resend",
        resend_api_key="rk-test",
        resend_from_email="sandbox@aios.local",
    )
    registry = build_business_execution_registry(
        settings=settings,
        sandbox_senders={"email_resend": lambda **kw: sent.append(kw) or {"id": "1"}},
    )

    email = registry.get("email_resend")
    assert email is not None and email.approved is True

    result = await registry.execute(
        adapter="email_resend",
        action="send_email",
        payload={"to": "u@example.test", "subject": "s", "body": "b"},
        idempotency_key="idem-csv-ok",
    )
    assert result.ok is True
    assert len(sent) == 1

    with pytest.raises(ExecutionDenied, match="not approved"):
        await registry.execute(
            adapter="whatsapp_evolution",
            action="send_text",
            payload={"recipient": "5511", "org_id": "org1", "approved": True, "text": "hi"},
            idempotency_key="idem-wa-denied",
        )


async def test_per_adapter_flag_denied_when_missing_config():
    settings = SimpleNamespace(execution_adapter_email_resend_approved=True)
    registry = build_business_execution_registry(settings=settings)

    email = registry.get("email_resend")
    assert email is not None
    assert email.approved is False
    assert registry.missing_config.get("email_resend") == [
        "AIOS_RESEND_API_KEY",
        "AIOS_RESEND_FROM_EMAIL",
    ]

    with pytest.raises(ExecutionDenied, match="not approved"):
        await registry.execute(
            adapter="email_resend",
            action="send_email",
            payload={"to": "u@example.test", "subject": "s", "body": "b"},
            idempotency_key="idem-missing-config",
        )


async def test_native_approval_reports_missing_client():
    settings = SimpleNamespace(
        execution_adapter_calendar_native_approved=True,
        # no client wired
    )
    registry = build_business_execution_registry(settings=settings)
    cal = registry.get("calendar_native")
    assert cal is not None
    assert cal.approved is False
    assert registry.missing_config.get("calendar_native") == ["calendar_native client (schedule_service runner)"]

    # Legacy approval name calendar_calcom counts for native during migration.
    settings_ok = SimpleNamespace(
        execution_approved_adapters="calendar_calcom",
    )
    registry_ok = build_business_execution_registry(
        settings=settings_ok,
        sandbox_senders={"calendar_native": SimpleNamespace(availability=lambda **_: {"ok": True, "slots": []})},
    )
    cal_ok = registry_ok.get("calendar_native")
    assert cal_ok is not None and cal_ok.approved is True


async def test_registry_wires_real_whatsapp_sender_when_approved_and_configured():
    from types import SimpleNamespace as _SN

    settings = _SN(
        execution_approved_adapters="whatsapp_evolution",
        evolution_server_url="http://evolution:8080",
        evolution_api_key="evo-key",
        evolution_instance="pixor",
    )
    registry = build_business_execution_registry(settings=settings)

    wa = registry.get("whatsapp_evolution")
    assert wa is not None and wa.approved is True
    assert callable(getattr(wa, "sender", None))


async def test_registry_wires_real_email_sender_when_approved_and_configured():
    from types import SimpleNamespace as _SN

    settings = _SN(
        execution_approved_adapters="email_resend",
        resend_api_key="rk-test",
        resend_from_email="noreply@example.com",
    )
    registry = build_business_execution_registry(settings=settings)

    email = registry.get("email_resend")
    assert email is not None and email.approved is True
    assert callable(getattr(email, "sender", None))


async def test_registry_wires_injected_native_client_when_approved():
    from types import SimpleNamespace as _SN

    settings = _SN(
        execution_approved_adapters="calendar_native",
    )
    fake_client = _SN(availability=lambda **_: {"ok": True, "slots": []})
    registry = build_business_execution_registry(
        settings=settings,
        sandbox_senders={"calendar_native": fake_client},
    )

    cal = registry.get("calendar_native")
    assert cal is not None and cal.approved is True
    assert getattr(cal, "client", None) is not None


async def test_registry_no_real_sender_without_approval():
    from types import SimpleNamespace as _SN

    settings = _SN(
        evolution_server_url="http://evolution:8080",
        evolution_api_key="evo-key",
    )
    registry = build_business_execution_registry(settings=settings)

    wa = registry.get("whatsapp_evolution")
    assert wa is not None and wa.approved is False
    assert getattr(wa, "sender", None) is None
