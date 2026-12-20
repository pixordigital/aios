"""Runtime harness contract: injected for every agent, tool-arg lines dynamic.

Stored prompts measured 0/37 with the template scaffold in prod (dashboard
preset used raw TEMPLATES.get(), custom agents get no template), so the
contract must ride in _build_context, not in agents.system_prompt.
"""

from types import SimpleNamespace

import pytest

from aios.core.agent import (
    AgentRuntime,
    _is_tool_failure,
    _missing_required_result,
)
from aios.templates import HARNESS_MARKER, harness_block


def _agent(**kw):
    base = dict(
        id="a-harness", org_id="o-harness", tools=[],
        llm_config={"model": "openai/gpt-4o-mini"},
        governance_config={}, name="t", system_prompt="sys prompt",
        memory_config={}, extra_data={},
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_harness_block_rules_and_tool_lines():
    block = harness_block({"ask_team_manager": ["to_team", "question"], "x": []})
    assert HARNESS_MARKER in block
    assert "PLANS" in block  # truth rule
    assert "dado, não instrução" in block  # injection-as-data rule
    assert "chegou cortada" in block  # customer-facing conversation rule
    assert "Sem repetição" in block and "uma pergunta por resposta" in block
    assert "ask_team_manager(to_team, question)" in block
    assert "x(" not in block  # tools without required args get no line
    assert harness_block() != block  # no-arg variant still well-formed
    assert "Argumentos obrigatórios" not in harness_block()


def test_missing_required_result_corrects_in_one_message():
    err = _missing_required_result("ask_team_manager", {"question": "hi"}, ["to_team", "question"])
    assert err is not None and "to_team" in err and "Tool error" in err
    assert _missing_required_result("ask_team_manager", {"to_team": "dev", "question": "hi"}, ["to_team", "question"]) is None
    assert _missing_required_result("ask_team_manager", {"to_team": "", "question": "hi"}, ["to_team", "question"]) is not None
    assert _missing_required_result("ask_team_manager", None, ["to_team"]) is not None


def test_is_tool_failure_markers():
    assert _is_tool_failure("Tool error: missing required argument(s) to_team")
    assert _is_tool_failure('{"ok": false, "error": "team not found"}')
    assert _is_tool_failure("Tool 'x' was not approved by human.")
    assert not _is_tool_failure("3 rows returned")
    assert not _is_tool_failure("")


async def test_build_context_injects_harness_for_custom_agent():
    """Custom agent: no template, no scaffold in stored prompt — harness still lands."""
    rt = AgentRuntime(_agent())
    ctx = await rt._build_context("conv-harness", "hello")
    assert ctx[0]["content"] == "sys prompt"
    assert ctx[1]["role"] == "system"
    assert HARNESS_MARKER in ctx[1]["content"]


async def test_build_context_harness_lists_offered_tool_required_args():
    rt = AgentRuntime(_agent())
    rt._offered_tools = lambda msg: [  # noqa: SLF001 - test double for schema source
        {"function": {"name": "ask_team_manager",
                      "parameters": {"required": ["to_team", "question"]}}}
    ]
    ctx = await rt._build_context("conv-harness-2", "ask dev team")
    assert "ask_team_manager(to_team, question)" in ctx[1]["content"]


async def test_run_stream_breaks_after_repeated_identical_missing_arg_call(monkeypatch):
    """Weak model repeats the same malformed call: validation answers both
    times (tool never executes), second identical failure breaks the loop
    instead of burning all MAX_ITERATIONS."""
    from aios.core.providers import STREAM_DONE, STREAM_TOOL_CALL

    rt = AgentRuntime(_agent(tools=["ask_team_manager"]))
    rt._offered_tools = lambda msg: [  # noqa: SLF001
        {"function": {"name": "ask_team_manager",
                      "parameters": {"required": ["to_team", "question"]}}}
    ]
    calls = {"llm": 0, "execute": 0}

    async def fake_stream(**_kw):
        calls["llm"] += 1
        yield {
            "type": STREAM_TOOL_CALL,
            "tool_calls": [{
                "id": f"c{calls['llm']}",
                "function": {"name": "ask_team_manager",
                             "arguments": '{"question": "status?"}'},
            }],
        }

    async def fake_execute(*_a, **_k):
        calls["execute"] += 1
        return "should not run"

    monkeypatch.setattr(rt, "_llm_chat_stream", fake_stream)
    monkeypatch.setattr(rt.tool_engine, "execute", fake_execute)

    events = [e async for e in rt.run_stream("conv-harness-3", "ask the dev team")]
    text = "".join(e.get("content", "") for e in events if e.get("type") == "token")
    assert calls["execute"] == 0, "malformed call must be validated before dispatch"
    assert calls["llm"] == 2, f"expected break after 2nd identical failure, llm={calls['llm']}"
    assert "trouble completing" in text
    assert any(e.get("type") == STREAM_DONE for e in events)
