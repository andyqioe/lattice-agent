"""The harness reads an MCP config and builds the mcpfs mount command.

These tests need no FUSE. tests/mcpfs has the tests that mount.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from lattice_agent import mcpfs


def test_load_config(tmp_path: Path) -> None:
    config = _write(
        tmp_path,
        {
            "mcpServers": {
                "local": {"command": "python3", "args": ["server.py", "-v"]},
                "docs": {"url": "https://example.com/mcp", "timeout_s": 60},
            }
        },
    )

    assert mcpfs.load_config(config) == {
        "local": mcpfs.StdioServer(command="python3", args=("server.py", "-v")),
        "docs": mcpfs.HttpServer(url="https://example.com/mcp", timeout_s=60),
    }


@pytest.mark.parametrize(
    ("servers", "error"),
    [
        ({"a": {"command": "x", "url": "https://x"}}, "Extra inputs are not permitted"),
        ({"a": {}}, "Field required"),
        ({"a": {"url": "https://x", "args": ["y"]}}, "Extra inputs are not permitted"),
        ({"a": {"command": "x", "env": {"K": "V"}}}, "Extra inputs are not permitted"),
        ({"a": {"command": "x", "timeout_s": 0}}, "greater than 0"),
        ({"a": {"command": "x", "timeout_s": "5"}}, "valid integer"),
        ({"a": {"command": ["x"]}}, "valid string"),
        ({}, "mcpServers: Dictionary should have at least 1 item"),
    ],
    ids=[
        "command-and-url",
        "no-transport",
        "args-with-url",
        "unknown-key",
        "zero-timeout",
        "string-timeout",
        "command-list",
        "no-servers",
    ],
)
def test_load_config_rejects_servers(
    tmp_path: Path, servers: dict[str, object], error: str
) -> None:
    config = _write(tmp_path, {"mcpServers": servers})

    with pytest.raises(mcpfs.McpfsError, match="is not a valid MCP config") as raised:
        mcpfs.load_config(config)
    assert error in str(raised.value)


def test_load_config_rejects_files(tmp_path: Path) -> None:
    not_json = tmp_path / "not.json"
    not_json.write_text("{")
    no_servers = _write(tmp_path, {"servers": {}})

    with pytest.raises(mcpfs.McpfsError, match="file: Invalid JSON"):
        mcpfs.load_config(not_json)
    with pytest.raises(mcpfs.McpfsError, match="mcpServers: Field required"):
        mcpfs.load_config(no_servers)
    with pytest.raises(mcpfs.McpfsError, match="cannot read the MCP config"):
        mcpfs.load_config(tmp_path / "missing.json")


def test_build_args() -> None:
    servers: dict[str, mcpfs.Server] = {
        "local": mcpfs.StdioServer(command="python3", args=("server.py",)),
        "docs": mcpfs.HttpServer(url="https://example.com/mcp", timeout_s=60),
        "slow": mcpfs.StdioServer(command="slow-server", timeout_s=1),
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
    servers: dict[str, mcpfs.Server] = {"a": mcpfs.StdioServer(command="x")}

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
    assert "`/tmp/mcp/search --tools WORDS`" in hint
    assert "`/tmp/mcp/tools/NAME --help`" in hint
    assert "`/tmp/mcp/tools/NAME '{\"option\": VALUE}'`" in hint
    assert "/tmp/mcp/SERVER/error.txt" in hint


def _write(tmp_path: Path, config: object) -> Path:
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps(config))
    return path
