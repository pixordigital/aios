"""Formal ask/deny guardrail policy (action_policy fail-closed)."""

import json

import pytest

from aios.core.action_policy import requires_human_approval


def test_hard_deny_never_runs_without_approval():
    # destructive tools are in the always-approval set
    assert requires_human_approval("crm_delete_deal", {})
    # unknown tools fail closed
    assert requires_human_approval("totally_unknown_tool_xyz", {})


def test_ask_rules_require_approval():
    assert requires_human_approval("send_email", {"to": ["a@example.com"]})
    assert requires_human_approval("voice_call", {})


def test_low_risk_steps_do_not_require_approval():
    assert not requires_human_approval("read_file", {"path": "/tmp/x"})
    assert not requires_human_approval("rag_search", {"query": "pricing"})


async def test_deny_rules_beat_approval():
    from aios.core.action_policy import DENY_RULES
    from aios.core.tools import ToolEngine, ToolExecutionError

    DENY_RULES.add("calculator")
    try:
        eng = ToolEngine(["calculator"])
        with pytest.raises(ToolExecutionError, match="deny"):
            await eng.execute("calculator", json.dumps({"expression": "1+1"}))
    finally:
        DENY_RULES.discard("calculator")


async def test_deny_rules_from_settings(monkeypatch):
    from aios.config import settings

    monkeypatch.setattr(settings, "guardrail_deny_tools", "calculator, send_email")
    from aios.core.action_policy import is_denied

    assert is_denied("calculator")
    assert is_denied("send_email")
    assert not is_denied("read_file")


async def test_org_deny_tools_block_execution(test_db_session, test_org):
    from aios.core.tools import ToolEngine, ToolExecutionError

    test_org.extra_data = {"guardrail_deny_tools": "calculator, send_email"}
    await test_db_session.commit()

    eng = ToolEngine(["calculator"], org_id=test_org.id)
    with pytest.raises(ToolExecutionError, match="org deny"):
        await eng.execute("calculator", "{}")


async def test_org_deny_tools_from_list(test_db_session, test_org):
    from aios.core.tools import ToolEngine, ToolExecutionError

    test_org.extra_data = {"guardrail_deny_tools": ["calculator", "send_email"]}
    await test_db_session.commit()

    eng = ToolEngine(["send_email"], org_id=test_org.id)
    with pytest.raises(ToolExecutionError, match="org deny"):
        await eng.execute("send_email", "{}")
