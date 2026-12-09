"""The mock MCP server serves the catalog tools of one server, and logs each call.

The tests start the mock over stdio with the MCP client of the SDK, as the
harness does.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import mcp_types as types
from mcp import Client, StdioServerParameters

from evals.retrieval import mock_server
from evals.retrieval.catalog import load_catalog

_SCRIPT: Final = Path(mock_server.__file__)


def test_list_one_server(tmp_path: Path) -> None:
    server = _start(
        "--catalog-server", "elasticache", "--call-log", tmp_path / "calls.jsonl"
    )

    tools = asyncio.run(_list_tools(server))

    expected = [tool for tool in load_catalog() if tool.server == "elasticache"]
    assert [(tool.name, tool.description, tool.input_schema) for tool in tools] == [
        (tool.name, tool.description, tool.input_schema) for tool in expected
    ]


def test_list_all_servers(tmp_path: Path) -> None:
    server = _start("--call-log", tmp_path / "calls.jsonl")

    tools = asyncio.run(_list_tools(server))

    assert [tool.name for tool in tools] == [tool.name for tool in load_catalog()]


def test_call_logs(tmp_path: Path) -> None:
    """A call with any arguments gets the fixed reply and adds one log line."""
    call_log = tmp_path / "calls.jsonl"
    server = _start("--catalog-server", "elasticache", "--call-log", call_log)
    arguments = {"source_type": "cache-cluster", "extra": [1, "two"]}

    result = asyncio.run(_call_tool(server, "describe-events", arguments))

    assert not result.is_error
    assert result.content == [
        types.TextContent(
            text="Mock result: the call reached describe-events. No real service ran."
        )
    ]
    [line] = call_log.read_text().splitlines()
    record = json.loads(line)
    assert datetime.fromisoformat(record.pop("time")).tzinfo is not None
    assert record == {
        "server": "elasticache",
        "tool": "describe-events",
        "arguments": arguments,
    }


def test_call_other_server_tool(tmp_path: Path) -> None:
    """A tool of another server is unknown, and the call log stays empty."""
    call_log = tmp_path / "calls.jsonl"
    server = _start("--catalog-server", "elasticache", "--call-log", call_log)

    result = asyncio.run(_call_tool(server, "manage_aws_glue_tables", {}))

    assert result.is_error
    assert not call_log.exists()


def test_unknown_server(tmp_path: Path) -> None:
    run = subprocess.run(
        [
            sys.executable,
            str(_SCRIPT),
            "--catalog-server",
            "nope",
            "--call-log",
            "x.jsonl",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert run.returncode == 2
    assert "has no server nope" in run.stderr


def _start(*args: str | Path) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable, args=[str(_SCRIPT), *map(str, args)]
    )


async def _list_tools(server: StdioServerParameters) -> list[types.Tool]:
    async with Client(server) as client:
        return (await client.list_tools()).tools


async def _call_tool(
    server: StdioServerParameters, name: str, arguments: dict[str, Any]
) -> types.CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(name, arguments)
