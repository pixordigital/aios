"""HITL-disabled must not bypass high-impact action classes."""

import json
import types
import uuid

import pytest

from aios.core.action_policy import ActionClass, classify_tool_action
from aios.core.agent import AgentRuntime


def _runtime_hitl_off():
    uid = str(uuid.uuid4())
    agent = types.SimpleNamespace(
        id=f"hitl-bypass-{uid}",
        org_id=f"hitl-bypass-org-{uid}",
        tools=[],
        llm_config={"model": "openai/gpt-4o"},
        governance_config={"hitl_enabled": False, "autonomy": "autonomous"},
        name="t",
        system_prompt="",
        memory_config={},
        extra_data={},
    )
    return AgentRuntime(agent)


@pytest.mark.parametrize(
    ("tool", "args", "action_class"),
    [
        ("send_whatsapp", {}, ActionClass.EXTERNAL_COMMITMENT),
        ("crm_update_deal", {"stage": "closed_won"}, ActionClass.MONEY),
        ("send_email", {"to": [f"u{i}@example.com" for i in range(100)]}, ActionClass.BULK_COMMS),
    ],
)
def test_hitl_disabled_keeps_high_impact_classes(tool, args, action_class):
    rt = _runtime_hitl_off()
    assert classify_tool_action(tool, args).action_class is action_class
    reason = rt._hitl_tool_reason(tool, json.dumps(args))
    assert reason, f"{action_class.value} bypassed when hitl_enabled=false"


def test_hitl_disabled_allows_benign_tool():
    rt = _runtime_hitl_off()
    assert rt._hitl_tool_reason("calculator", "{}") == ""
