"""The dummy MCP server has 50 tools. These tests need no FUSE."""

from __future__ import annotations

import asyncio
from typing import Any

import dummy_server
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult


def test_catalog_has_50_tools() -> None:
    tools = asyncio.run(dummy_server.build_server().list_tools())

    names = [tool.name for tool in tools]
    assert len(set(names)) == dummy_server.TOOL_COUNT == 50
    for tool in tools:
        assert tool.description, tool.name
        assert tool.input_schema["type"] == "object", tool.name


def test_tools_answer() -> None:
    server = dummy_server.build_server("probe")

    assert _call(server, "add", first=2, second=3) == {"result": 5}
    assert _call(server, "compare_numbers", first=1, second=2) == {"result": "less"}
    assert _call(server, "get_info") == {"name": "probe", "tool_count": 50}


def _call(server: MCPServer, name: str, **arguments: Any) -> Any:
    result = asyncio.run(server.call_tool(name, arguments))
    assert isinstance(result, CallToolResult)
    return result.structured_content
