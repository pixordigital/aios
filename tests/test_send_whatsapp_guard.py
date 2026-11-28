"""send_whatsapp must not bypass the WhatsApp channel safety path."""

import pytest


def _install(
    monkeypatch,
    *,
    owned=True,
    guard=(True, ""),
    guard_error=None,
    quarantined=False,
    quarantine_error=None,
    send_result=None,
):
    import aios.core.evolution_api as evo
    import aios.core.whatsapp.anti_ban.signals as signals
    import aios.core.whatsapp_guard as guard_mod
    from aios.tools import send_whatsapp as wa_tool

    calls = {"ownership": [], "guard": [], "quarantine": [], "send": []}

    async def _owned(org_id, instance):
        calls["ownership"].append((org_id, instance))
        return owned

    async def _guard(to, text, **kwargs):
        calls["guard"].append((to, text, kwargs))
        if guard_error is not None:
            raise guard_error
        return guard

    async def _quarantine(org_id, instance):
        calls["quarantine"].append((org_id, instance))
        if quarantine_error is not None:
            raise quarantine_error
        return quarantined

    async def _send(instance, number, text):
        calls["send"].append((instance, number, text))
        return {"ok": True} if send_result is None else send_result

    monkeypatch.setattr(wa_tool, "_instance_is_owned", _owned)
    monkeypatch.setattr(guard_mod, "guard_send", _guard)
    monkeypatch.setattr(signals, "is_quarantined", _quarantine)
    monkeypatch.setattr(evo, "evo_send_text", _send)
    return calls


def _tool(instance=None):
    from aios.tools.send_whatsapp import SendWhatsAppTool

    tool = SendWhatsAppTool()
    tool._org_id = "org-1"
    tool._instance = instance or ""
    return tool


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "to",
    ["155", "abc1234567", "+55 11 99999-9999", "1203630@g.us", "1555123456789012"],
)
async def test_invalid_number_rejected(monkeypatch, to):
    calls = _install(monkeypatch)
    out = await _tool().run(to=to, text="oi", instance="wa-1")
    assert out["ok"] is False and "digits" in out["error"], out
    assert calls["guard"] == [] and calls["send"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("instance", ["", "  ", "../wa", "wa/x", "wa..x", "wa%2Fx", "wa.exe"])
async def test_missing_or_unsafe_instance_rejected(monkeypatch, instance):
    calls = _install(monkeypatch)
    out = await _tool().run(to="15551234567", text="oi", instance=instance)
    assert out["ok"] is False, out
    assert calls["ownership"] == [] and calls["guard"] == [] and calls["send"] == []


@pytest.mark.asyncio
async def test_guard_denial_blocks_send(monkeypatch):
    calls = _install(monkeypatch, guard=(False, "opt-out"))
    out = await _tool().run(to="15551234567", text="oi", instance="wa-1")
    assert out == {"ok": False, "error": "WhatsApp send blocked: opt-out"}
    assert calls["guard"] == [("15551234567", "oi", {"provider": "evolution", "instance": "wa-1"})]
    assert calls["send"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_at", ["guard", "quarantine"])
async def test_guard_error_fails_closed(monkeypatch, fail_at):
    kwargs = (
        {"guard_error": RuntimeError("guard down")}
        if fail_at == "guard"
        else {"quarantine_error": RuntimeError("db down")}
    )
    calls = _install(monkeypatch, **kwargs)
    out = await _tool().run(to="15551234567", text="oi", instance="wa-1")
    assert out["ok"] is False and "guard" in out["error"], out
    assert calls["send"] == []


@pytest.mark.asyncio
async def test_quarantined_instance_blocks_send(monkeypatch):
    calls = _install(monkeypatch, quarantined=True)
    out = await _tool().run(to="15551234567", text="oi", instance="wa-1")
    assert out["ok"] is False and "quarantined" in out["error"], out
    assert calls["quarantine"] == [("org-1", "wa-1")]
    assert calls["send"] == []


@pytest.mark.asyncio
async def test_happy_path_sends_through_guard(monkeypatch):
    calls = _install(monkeypatch)
    out = await _tool().run(to="+15551234567@s.whatsapp.net", text="  oi  ", instance="wa-1")
    assert out == {"ok": True, "to": "15551234567", "instance": "wa-1"}
    assert calls["ownership"] == [("org-1", "wa-1")]
    assert calls["guard"] == [("15551234567", "oi", {"provider": "evolution", "instance": "wa-1"})]
    assert calls["quarantine"] == [("org-1", "wa-1")]
    assert calls["send"] == [("wa-1", "15551234567", "oi")]
