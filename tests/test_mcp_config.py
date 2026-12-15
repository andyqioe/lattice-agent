"""The harness reads the MCP servers of a run from an MCP config file."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lattice_agent import mcp_config
from lattice_agent.mcp_config import HttpServer, StdioServer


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

    assert mcp_config.load_config(config) == {
        "local": StdioServer(command="python3", args=("server.py", "-v")),
        "docs": HttpServer(url="https://example.com/mcp", timeout_s=60),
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

    with pytest.raises(
        mcp_config.ConfigError, match="is not a valid MCP config"
    ) as raised:
        mcp_config.load_config(config)
    assert error in str(raised.value)


def test_load_config_rejects_files(tmp_path: Path) -> None:
    not_json = tmp_path / "not.json"
    not_json.write_text("{")
    no_servers = _write(tmp_path, {"servers": {}})

    with pytest.raises(mcp_config.ConfigError, match="file: Invalid JSON"):
        mcp_config.load_config(not_json)
    with pytest.raises(mcp_config.ConfigError, match="mcpServers: Field required"):
        mcp_config.load_config(no_servers)
    with pytest.raises(mcp_config.ConfigError, match="cannot read the MCP config"):
        mcp_config.load_config(tmp_path / "missing.json")


def _write(tmp_path: Path, config: object) -> Path:
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps(config))
    return path
