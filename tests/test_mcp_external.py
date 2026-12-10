"""External MCP tool: registry wiring + fail-closed action policy."""

from aios.core.action_policy import requires_human_approval
from aios.core.tools import ToolEngine
from aios.tools.mcp_external import McpExternalTool


def test_mcp_external_registered_in_tool_registry():
    from aios.tools.registry import TOOL_REGISTRY
    entry = TOOL_REGISTRY.get("mcp_external")
    assert entry is not None
    assert entry["code_reference"] == "aios.tools.mcp_external.McpExternalTool"


def test_mcp_external_module_allowed_and_loadable():
    from aios.core.tools import _ALLOWED_MODULES
    assert "aios.tools.mcp_external" in _ALLOWED_MODULES
    eng = ToolEngine(["mcp_external"])
    tool = eng._load("mcp_external")
    assert isinstance(tool, McpExternalTool)


def test_mcp_external_fails_closed_without_approval():
    assert requires_human_approval(
        "mcp_external", {"server_url": "http://x", "tool": "t"}
    )


async def test_mcp_external_call_error_handled():
    tool = McpExternalTool()
    res = await tool.run(server_url="http://127.0.0.1:1", tool="nope")
    assert "error" in res
