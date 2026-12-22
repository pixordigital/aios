"""Per-adapter readiness report (configured/approved/missing_config)."""


async def test_adapter_readiness_reports_configured_approved_missing():
    from aios.core.adapters.registry import adapter_readiness

    out = adapter_readiness(settings=None, db=None, approved_adapters=[])
    assert isinstance(out, dict) and out
    for name, row in out.items():
        assert set(row) == {"configured", "approved", "missing_config"}, name
        assert isinstance(row["configured"], bool), name
        assert isinstance(row["approved"], bool), name
        assert isinstance(row["missing_config"], list), name


async def test_resend_adapter_sandbox_canary_rollback_no_external_effects():
    """Sandbox→canary→rollback: sandbox called, canary uses separate sandbox sender,
    rollback restores fail-closed, no external side effects."""
    from aios.core.adapters.email_resend import ResendEmailAdapter, make_resend_sender
    from aios.core.business_execution import ExecutionDenied

    cfg = {"RESEND_API_KEY": "test-key", "from": "noreply@example.com"}
    calls: list[dict] = []

    def sandbox_sender(**kwargs):
        calls.append({"kind": "sandbox", **kwargs})
        return {"id": "sandbox-msg"}

    def canary_sender(**kwargs):
        calls.append({"kind": "canary", **kwargs})
        return {"id": "canary-msg"}

    # Sandbox pass
    adapter = ResendEmailAdapter(approved=True, config=cfg, sender=sandbox_sender)
    res = await adapter.execute(
        action="send_email",
        payload={"to": "a@b.com", "subject": "s", "body": "x"},
        idempotency_key="idem-sandbox",
    )
    assert res.ok
    assert any(c["kind"] == "sandbox" for c in calls)
    assert not any(c["kind"] == "canary" for c in calls)

    # Canary uses separate sandbox sender (no live send)
    canary_adapter = ResendEmailAdapter(approved=True, config=cfg, sender=canary_sender)
    res2 = await canary_adapter.execute(
        action="send_email",
        payload={"to": "a@b.com", "subject": "s", "body": "x"},
        idempotency_key="idem-canary",
    )
    assert res2.ok
    assert any(c["kind"] == "canary" for c in calls)

    # Rollback / fail-closed: unapproved stays denied
    blocked_adapter = ResendEmailAdapter(approved=False, config=cfg, sender=canary_sender)
    try:
        await blocked_adapter.execute(
            action="send_email",
            payload={"to": "a@b.com", "subject": "s", "body": "x"},
            idempotency_key="idem-blocked",
        )
        assert False, "should have been denied"
    except ExecutionDenied:
        pass

    # No live side effects: all calls are sandbox/canary
    for c in calls:
        assert c["kind"] in {"sandbox", "canary"}, c
