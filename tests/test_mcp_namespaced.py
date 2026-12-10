"""Namespaced external MCP tools: registration + per-tool policy + routing."""

from aios.core.action_policy import TOOL_ACTION_CLASSES, ActionClass, requires_human_approval
from aios.tools.mcp_external import namespaced_tool_name, register_mcp_tools
from aios.tools.registry import TOOL_REGISTRY


def test_namespaced_tool_name_safe():
    assert namespaced_tool_name("feed-hive", "send post") == "mcp__feed_hive__send_post"
    assert namespaced_tool_name("x", "") == "mcp__x__server"


async def test_register_mcp_tools_namespaced_and_policy(monkeypatch):
    import aios.tools.mcp_external as m

    async def fake_list(server_url):
        assert server_url == "http://feedhive.test/mcp"
        return [
            {"name": "create_draft", "description": "Create draft", "inputSchema": {"type": "object"}},
            {"name": "schedule_post", "description": "Schedule post", "inputSchema": {"type": "object"}},
        ]

    monkeypatch.setattr(m, "list_mcp_tools", fake_list)

    registered = await register_mcp_tools(
        "feedhive", "http://feedhive.test/mcp", policy={"create_draft": "reversible_internal"}
    )
    assert "mcp__feedhive__create_draft" in registered
    assert "mcp__feedhive__schedule_post" in registered

    entry = TOOL_REGISTRY["mcp__feedhive__create_draft"]
    assert entry["dynamic"] is True
    assert entry["instance"].name == "mcp__feedhive__create_draft"

    # per-tool classification applied; unlisted tool stays fail-closed
    assert TOOL_ACTION_CLASSES["mcp__feedhive__create_draft"] == ActionClass.REVERSIBLE_INTERNAL
    assert not requires_human_approval("mcp__feedhive__create_draft", {})
    assert requires_human_approval("mcp__feedhive__schedule_post", {})


async def test_namespaced_call_routes_to_original_tool(monkeypatch):
    import aios.tools.mcp_external as m

    async def fake_list(server_url):
        return [{"name": "get_weather", "description": "w", "inputSchema": {}}]

    calls = []

    async def fake_call(server_url, tool_name, arguments=None):
        calls.append((server_url, tool_name, arguments))
        return {"result": "sunny"}

    monkeypatch.setattr(m, "list_mcp_tools", fake_list)
    monkeypatch.setattr(m, "call_mcp_tool", fake_call)

    await register_mcp_tools("weather", "http://w.test/mcp", policy={"get_weather": "read_internal"})
    name = namespaced_tool_name("weather", "get_weather")
    tool = TOOL_REGISTRY[name]["instance"]
    out = await tool.run(location="Lisbon")
    assert out == {"result": "sunny"}
    assert calls == [("http://w.test/mcp", "get_weather", {"location": "Lisbon"})]
