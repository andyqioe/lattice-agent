"""Fixtures of the mcpfs tests: the mcpfs binary and the dummy MCP server.

The tests that mount need Linux with FUSE 3, and the mcpfs-fusefs binary of the
mcpfs branch integrate/partial-mount-and-timeouts on PATH. They skip where these
are missing, for example on macOS.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest

from lattice_agent import mcpfs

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
def make_dummy() -> Callable[..., mcpfs.StdioServer]:
    """Returns a factory of configs that start the dummy server."""

    def _make(
        name: str = "dummy", timeout_s: int | None = None, delay_s: float = 0.0
    ) -> mcpfs.StdioServer:
        return mcpfs.StdioServer(
            command=sys.executable,
            args=(str(DUMMY_SERVER), "--name", name, "--delay-s", str(delay_s)),
            timeout_s=timeout_s,
        )

    return _make
