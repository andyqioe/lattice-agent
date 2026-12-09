"""Fixtures of the MCP tests: the mcpfs binary, the dummy MCP server, and the
scripted LLM.

The tests that mount need Linux with FUSE 3, and the mcpfs-fusefs binary of the
mcpfs branch integrate/partial-mount-and-timeouts on PATH. They skip where these
are missing, for example on macOS. The tests of the native MCP mode need no FUSE.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

import pytest
from cli_runs import StartLLM
from mock_llm import MockLLM, ToolCall

from lattice_agent.mcp_config import StdioServer

DUMMY_SERVER: Final = Path(__file__).with_name("dummy_server.py")


@pytest.fixture(scope="session")
def fusefs() -> str:
    """Returns the mcpfs-fusefs binary, or skips the test where mcpfs cannot mount."""
    fusefs = shutil.which("mcpfs-fusefs")
    if fusefs is None:
        pytest.skip("mcpfs-fusefs is not on PATH")
    if shutil.which("fusermount3") is None:
        pytest.skip("fusermount3 is not on PATH: mcpfs needs Linux with FUSE 3")
    return fusefs


@pytest.fixture(scope="session")
def make_dummy() -> Callable[..., StdioServer]:
    """Returns a factory of configs that start the dummy server."""

    def _make(
        name: str = "dummy", timeout_s: int | None = None, delay_s: float = 0.0
    ) -> StdioServer:
        return StdioServer(
            command=sys.executable,
            args=(str(DUMMY_SERVER), "--name", name, "--delay-s", str(delay_s)),
            timeout_s=timeout_s,
        )

    return _make


@pytest.fixture
def start_llm() -> Iterator[StartLLM]:
    """Returns a function that serves a script, and stops the servers after the test."""
    servers: list[MockLLM] = []

    def _start(script: list[ToolCall]) -> MockLLM:
        server = MockLLM(script)
        server.start()
        servers.append(server)
        return server

    yield _start
    for server in servers:
        server.stop()
