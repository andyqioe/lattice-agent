"""A mock MCP server that serves real tool names and descriptions from the
catalog of the retrieval eval, and logs each tool call.

    python evals/retrieval/mock_server.py --call-log PATH [--catalog-server NAME]

With --catalog-server, the mock serves the tools of one server of the catalog,
under the name of that server. Without it, the mock serves all the tools. The
option is not named --server, because mcpfs reads --server in the arguments of
a server as the start of the next server. Each tool
keeps its name, description, and input schema from the catalog. A call runs no
real service: it accepts any arguments, and every tool gives the same reply.

Each call adds one JSON line to the call log: the time, the server, the tool,
and the arguments. The mock servers of a run can share one call log.

MCP clients start the mock with few environment variables, so the script reads
only its arguments and the catalog, and it imports only the MCP SDK.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

REPLY: Final = "Mock result: the call reached {tool}. No real service ran."
# The name of the mock when it serves all the servers of the catalog.
CATALOG_NAME: Final = "retrieval-catalog"
_CATALOG_PATH: Final = Path(__file__).with_name("catalog.json")
_VERSION: Final = "1.0"


def load_tools(catalog: Path, server: str | None) -> list[types.Tool]:
    """Returns the MCP tools of server in the catalog, or all its tools."""
    entries = json.loads(catalog.read_text())
    selected = [entry for entry in entries if server in (None, entry["server"])]
    if not selected:
        raise ValueError(f"the catalog {catalog} has no server {server}")
    return [
        types.Tool(
            name=entry["name"],
            description=entry["description"],
            input_schema=entry["inputSchema"],
        )
        for entry in selected
    ]


def build_server(tools: list[types.Tool], name: str, call_log: Path) -> Server[Any]:
    """Returns an MCP server of the tools that logs each call to call_log."""
    tool_names = {tool.name for tool in tools}

    async def list_tools(
        _context: ServerRequestContext[Any],
        _params: types.PaginatedRequestParams | None,
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        _context: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        if params.name not in tool_names:
            return _reply(f"Unknown tool: {params.name}", is_error=True)
        _log_call(call_log, name, params.name, params.arguments or {})
        return _reply(REPLY.format(tool=params.name), is_error=False)

    return Server(
        name, version=_VERSION, on_list_tools=list_tools, on_call_tool=call_tool
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="mock_server", description=__doc__)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=_CATALOG_PATH,
        help="the catalog file (default: catalog.json next to this script)",
    )
    parser.add_argument(
        "--catalog-server",
        help="the catalog server to serve (default: all the servers)",
    )
    parser.add_argument(
        "--call-log",
        type=Path,
        required=True,
        help="the JSON Lines file that gets one line for each tool call",
    )
    args = parser.parse_args()
    try:
        tools = load_tools(args.catalog, args.catalog_server)
    except ValueError as error:
        parser.error(str(error))
    server = build_server(tools, args.catalog_server or CATALOG_NAME, args.call_log)
    asyncio.run(_serve(server))


def _reply(text: str, is_error: bool) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(text=text)], is_error=is_error
    )


def _log_call(
    call_log: Path, server: str, tool: str, arguments: dict[str, Any]
) -> None:
    """Adds the call to the log with one write, so the lines of many servers
    do not mix."""
    record = {
        "time": datetime.now(UTC).isoformat(),
        "server": server,
        "tool": tool,
        "arguments": arguments,
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    descriptor = os.open(call_log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(descriptor, line.encode())
    finally:
        os.close(descriptor)


async def _serve(server: Server[Any]) -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


if __name__ == "__main__":
    main()
