"""The tool views of the VFS that the harness mounts.

mcpfs shows the tools of each server in SERVER/tools, and the tools of all the
servers in the merged view tools/. A name that two servers share gets the server
name as a prefix in the merged view. Each tool file is a script with its help in
comments, and the search script finds tools by name and description.
"""

from __future__ import annotations

import asyncio
import errno
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

import dummy_server
import pytest
from probes import run_command

from lattice_agent import mcpfs
from lattice_agent.mcp_config import Server, StdioServer

pytestmark = pytest.mark.mcpfs

TOOL_NAMES: Final = sorted(
    tool.name for tool in asyncio.run(dummy_server.build_server().list_tools())
)
SERVERS: Final = ("alpha", "beta")


@pytest.fixture(scope="module")
def single(
    fusefs: str,
    make_dummy: Callable[..., StdioServer],
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Path]:
    """A mount of one dummy server."""
    mountpoint = tmp_path_factory.mktemp("single") / "mcp"
    with mcpfs.mount({"dummy": make_dummy()}, mountpoint):
        yield mountpoint


@pytest.fixture(scope="module")
def merged(
    fusefs: str,
    make_dummy: Callable[..., StdioServer],
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Path]:
    """A mount of two dummy servers and one server that does not start."""
    servers: dict[str, Server] = {name: make_dummy(name) for name in SERVERS}
    missing = tmp_path_factory.mktemp("missing") / "no-such-server"
    servers["broken"] = StdioServer(command=str(missing))
    mountpoint = tmp_path_factory.mktemp("merged") / "mcp"
    with mcpfs.mount(servers, mountpoint):
        yield mountpoint


def test_single_view(single: Path) -> None:
    """With one server, the merged view keeps the tool names as they are."""
    assert sorted(os.listdir(single)) == ["dummy", "search", "tools"]
    assert sorted(os.listdir(single / "dummy" / "tools")) == TOOL_NAMES
    assert sorted(os.listdir(single / "tools")) == TOOL_NAMES
    assert (single / "tools" / "add").samefile(single / "dummy" / "tools" / "add")


def test_merged_view(merged: Path) -> None:
    """Two servers with the same tool names get prefixes in the merged view."""
    assert sorted(os.listdir(merged)) == [*SERVERS, "broken", "search", "tools"]
    for server in SERVERS:
        assert sorted(os.listdir(merged / server / "tools")) == TOOL_NAMES
    prefixed = sorted(f"{server}:{name}" for server in SERVERS for name in TOOL_NAMES)
    assert sorted(os.listdir(merged / "tools")) == prefixed
    assert (merged / "tools" / "beta:add").samefile(merged / "beta" / "tools" / "add")


def test_merged_routes(merged: Path) -> None:
    """A prefixed tool in the merged view calls the server that the prefix names."""
    for server in SERVERS:
        run = run_command(merged / "tools" / f"{server}:get_info")

        assert run.returncode == 0, run.stderr
        assert json.loads(run.stdout) == {"name": server, "tool_count": 50}


def test_failed_server(merged: Path) -> None:
    """A server that does not start shows its error, and the others still work."""
    broken = merged / "broken"

    assert os.listdir(broken) == ["error.txt"]
    assert "connecting to broken" in (broken / "error.txt").read_text()
    assert not [name for name in os.listdir(merged / "tools") if "broken" in name]


def test_tool_script(single: Path) -> None:
    """A tool file is a read-only Bash script with its help in comments."""
    tool = single / "dummy" / "tools" / "add"

    script = tool.read_text()
    assert script.startswith("#!/bin/bash\n")
    assert "# NAME\n#   add\n" in script
    assert "#   Add two integers.\n" in script
    assert os.access(tool, os.X_OK)
    with pytest.raises(OSError) as raised:
        tool.write_text("echo replaced\n")
    assert raised.value.errno in (errno.EROFS, errno.EACCES)


def test_tool_help(single: Path) -> None:
    run = run_command(single / "tools" / "round_number", "--help")

    assert run.returncode == 0, run.stderr
    assert "NAME\n  round_number\n" in run.stdout
    assert "Round a number to a count of decimal digits." in run.stdout
    assert "--value (required)  number" in run.stdout
    assert "--digits (optional)  integer\n    default  0\n" in run.stdout


def test_tool_xattrs(single: Path) -> None:
    tools = single / "dummy" / "tools"
    add = tools / "add"

    assert os.getxattr(add, "user.mcp.name") == b"add"
    assert os.getxattr(add, "user.mcp.description") == b"Add two integers."
    input_schema = json.loads(os.getxattr(add, "user.mcp.input_schema"))
    assert sorted(input_schema["properties"]) == ["first", "second"]
    output_schema = json.loads(os.getxattr(add, "user.mcp.output_schema"))
    assert output_schema["properties"]["result"]["type"] == "integer"
    # A plain text tool advertises no output schema.
    with pytest.raises(OSError) as raised:
        os.getxattr(tools / "echo_text", "user.mcp.output_schema")
    assert raised.value.errno == errno.ENODATA


def test_search_view(merged: Path) -> None:
    """search finds tools by name or description, and prints merged view paths."""
    by_name = _search(merged, "--tools", "palindrome")
    by_description = _search(merged, "--tools", "ADD TWO INTEGERS")

    assert by_name == [f"tools/{server}:check_palindrome" for server in SERVERS]
    assert by_description == [f"tools/{server}:add" for server in SERVERS]
    assert _search(merged, "--resources", "--skills", "palindrome") == []
    assert _search(merged, "no tool has this text") == []


def _search(root: Path, *args: str) -> list[str]:
    run = run_command(root / "search", *args)
    assert run.returncode == 0, run.stderr
    return sorted(run.stdout.splitlines())
