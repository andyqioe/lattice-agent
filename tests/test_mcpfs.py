"""The harness builds the mcpfs mount command and the mount hint.

These tests need no FUSE. tests/mcpfs has the tests that mount.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from lattice_agent import mcpfs
from lattice_agent.mcp_config import HttpServer, Server, StdioServer


def test_build_args() -> None:
    servers: dict[str, Server] = {
        "local": StdioServer(command="python3", args=("server.py",)),
        "docs": HttpServer(url="https://example.com/mcp", timeout_s=60),
        "slow": StdioServer(command="slow-server", timeout_s=1),
    }

    args = mcpfs.build_args(servers, Path("/tmp/mcp"))

    assert args == [
        "mount",
        "/tmp/mcp",
        "--allow-partial-mount",
        *["--server", "local", "stdio://", "--command", "python3", "server.py"],
        *["--server", "docs", "https://example.com/mcp", "--request-timeout", "60"],
        *["--server", "slow", "stdio://", "--request-timeout", "1"],
        *["--command", "slow-server"],
    ]


def test_build_args_refuses_server_flag() -> None:
    """mcpfs reads --server in the arguments of a server as the next server."""
    servers: dict[str, Server] = {
        "mock": StdioServer(command="python3", args=("mock.py", "--server", "a")),
        "local": StdioServer(command="python3", args=("server.py",)),
    }

    with pytest.raises(mcpfs.McpfsError, match="cannot start the servers mock: "):
        mcpfs.build_args(servers, Path("/tmp/mcp"))


@pytest.mark.parametrize("missing", ["mcpfs-fusefs", "setpriv", "fusermount3"])
def test_mount_needs_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in {"mcpfs-fusefs", "setpriv", "fusermount3"} - {missing}:
        command = bin_dir / name
        command.write_text("#!/bin/sh\nexit 1\n")
        command.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    servers: dict[str, Server] = {"a": StdioServer(command="x")}

    with (
        pytest.raises(mcpfs.McpfsError, match=f"{missing} is not on PATH"),
        mcpfs.mount(servers, tmp_path / "mcp"),
    ):
        pass
    assert not (tmp_path / "mcp").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="the mount table is in /proc")
def test_is_mounted(tmp_path: Path) -> None:
    link = tmp_path / "root"
    link.symlink_to("/")

    assert mcpfs.is_mounted(Path("/"))
    assert mcpfs.is_mounted(link)
    assert not mcpfs.is_mounted(tmp_path)
    assert not mcpfs.is_mounted(tmp_path / "missing")


def test_describe_mount() -> None:
    hint = mcpfs.describe_mount(Path("/tmp/mcp"))

    assert hint.startswith("MCP servers are mounted as files at /tmp/mcp.\n")
    assert "To find a tool, run `/tmp/mcp/search --tools WORDS`." in hint
    assert "`/tmp/mcp/tools/NAME --help`" in hint
    assert "`/tmp/mcp/tools/NAME '{\"option\": VALUE}'`" in hint
    assert "/tmp/mcp/SERVER/error.txt" in hint


def test_describe_mount_semantic() -> None:
    hint = mcpfs.describe_mount(Path("/tmp/mcp"), mcpfs.SearchMode.SEMANTIC)

    search = "`/tmp/mcp/search --semantic --tools 'WHAT YOU NEED'`"
    assert f"To find a tool, run {search}." in hint
    assert "--tools WORDS" not in hint
