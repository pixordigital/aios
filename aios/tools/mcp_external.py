"""MCP external tool — call tools on external MCP servers (Streamable HTTP).

Gap closed: external MCP servers become callable AIOS tools via
`mcp_external` (server_url + tool + arguments). Tool policy: external MCP
tool calls fail closed (approval required), matching the action policy for
external commitments.
"""

import logging
from contextlib import asynccontextmanager

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


@asynccontextmanager
async def connect_mcp_server(url: str):
    """Connect to an MCP server over Streamable HTTP and initialize the session."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with streamable_http_client(url) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


async def list_mcp_tools(server_url: str) -> list[dict]:
    """List tools exposed by an MCP server (name, description, inputSchema)."""
    async with connect_mcp_server(server_url) as session:
        result = await session.list_tools()
    return [
        {"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
        for t in (result.tools or [])
    ]


async def call_mcp_tool(server_url: str, tool_name: str, arguments: dict | None = None) -> dict:
    """Call one MCP tool and return its text content."""
    async with connect_mcp_server(server_url) as session:
        result = await session.call_tool(tool_name, arguments or {})
    texts = [
        getattr(item, "text", "")
        for item in (getattr(result, "content", None) or [])
        if getattr(item, "text", None)
    ]
    is_err = getattr(result, "is_error", None)
    if is_err is None:
        is_err = getattr(result, "isError", False)
    if is_err:
        return {"error": "MCP tool error: " + " ".join(texts)}
    return {"result": "\n".join(texts), "tool": tool_name}


class McpNamespacedTool(BaseTool):
    """One external MCP tool exposed as `mcp__<server>__<tool>`."""

    def __init__(self, name: str, description: str, parameters: dict,
                 server_url: str, tool_name: str):
        self.name = name
        self.description = description or name
        self.parameters = parameters or {"type": "object", "properties": {}}
        self._server_url = server_url
        self._tool_name = tool_name

    async def run(self, **kwargs) -> dict:
        try:
            return await call_mcp_tool(self._server_url, self._tool_name, kwargs or {})
        except Exception as e:
            logger.exception("mcp namespaced call failed %s", self.name)
            return {"error": f"MCP call failed: {e}"}


def _safe_ns(value: str) -> str:
    import re

    return re.sub(r"[^a-zA-Z0-9_]+", "_", (value or "").strip()).strip("_") or "server"


def namespaced_tool_name(server_key: str, tool_name: str) -> str:
    return f"mcp__{_safe_ns(server_key)}__{_safe_ns(tool_name)}"


async def register_mcp_tools(server_key: str, server_url: str, *, policy=None) -> list[str]:
    """List tools on an external MCP server; register each as `mcp__<server>__<tool>`.

    `policy`: optional per-tool action classification, {mcp_tool_name: class}
    (e.g. {"get_weather": "read_internal"}). Unlisted tools stay fail-closed
    UNKNOWN_SIDE_EFFECT (approval required); nothing bypasses approval checks.
    """
    from aios.core.action_policy import TOOL_ACTION_CLASSES, ActionClass

    policy = policy or {}
    discovered = await list_mcp_tools(server_url)
    registered: list[str] = []
    for tool in discovered:
        original = tool["name"]
        name = namespaced_tool_name(server_key, original)
        description = tool.get("description") or original
        input_schema = tool.get("inputSchema") or {"type": "object", "properties": {}}
        instance = McpNamespacedTool(
            name=name,
            description=description,
            parameters=input_schema,
            server_url=server_url,
            tool_name=original,
        )
        TOOL_REGISTRY[name] = {
            "code_reference": "aios.tools.mcp_external.McpNamespacedTool",
            "description": description,
            "input_schema": input_schema,
            "dynamic": True,
            "instance": instance,
        }
        override = policy.get(original) or policy.get(name)
        if override:
            try:
                TOOL_ACTION_CLASSES[name] = ActionClass(str(override))
            except ValueError:
                logger.warning("mcp policy override invalid class %r for %s; stays fail-closed", override, name)
        registered.append(name)
    return registered


class McpExternalTool(BaseTool):
    name = "mcp_external"
    description = (
        "Call a tool on an external MCP server (Streamable HTTP URL). "
        "Params: server_url, tool, arguments (MCP tool arguments)."
    )
    parameters = {
        "type": "object",
        "properties": {
            "server_url": {"type": "string", "description": "MCP server endpoint URL"},
            "tool": {"type": "string", "description": "MCP tool name"},
            "arguments": {"type": "object", "description": "MCP tool arguments"},
        },
        "required": ["server_url", "tool"],
    }

    async def run(self, server_url: str, tool: str, arguments: dict | None = None) -> dict:
        if not server_url or not tool:
            return {"error": "server_url and tool are required"}
        try:
            return await call_mcp_tool(server_url, tool, arguments or {})
        except Exception as e:
            logger.exception("mcp_external call failed url=%s tool=%s", server_url, tool)
            return {"error": f"MCP call failed: {e}"}


TOOL_REGISTRY["mcp_external"] = {
    "code_reference": "aios.tools.mcp_external.McpExternalTool",
    "description": McpExternalTool.description,
    "input_schema": McpExternalTool.parameters,
}
