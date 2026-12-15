"""Runs `lattice-agent run` as a subprocess, with a scripted LLM."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from mock_llm import MockLLM, ToolCall

from lattice_agent.mcp_config import Server

CLI: Final = Path(sys.executable).parent / "lattice-agent"
WAIT_TIMEOUT_S: Final = 120.0
FINISH: Final = ToolCall("finish", {"message": "done"})
# The environment variables of tracing and the LLM, which a CLI run sets itself.
_OWN_PREFIXES: Final = ("OTEL_", "LMNR_", "LLM_")

# Starts a scripted LLM that the test stops when it ends.
type StartLLM = Callable[[list[ToolCall]], MockLLM]


def make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    return workspace


def write_config(tmp_path: Path, servers: Mapping[str, Server]) -> Path:
    entries = {
        name: server.model_dump(mode="json", exclude_none=True)
        for name, server in servers.items()
    }
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": entries}))
    return config


def run_cli(
    llm: MockLLM, tmp_path: Path, *options: str | Path, **env: str | Path
) -> subprocess.CompletedProcess[str]:
    """Runs the CLI in the workspace of tmp_path until it stops."""
    process = start_cli(llm, tmp_path, *options, **env)
    try:
        stdout, _ = process.communicate(timeout=WAIT_TIMEOUT_S)
    finally:
        process.kill()
    stderr = read_stderr(tmp_path)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def start_cli(
    llm: MockLLM, tmp_path: Path, *options: str | Path, **env: str | Path
) -> subprocess.Popen[str]:
    """Starts a run of the CLI in the workspace of tmp_path.

    stderr goes to a file. A process that the run leaves behind can keep the
    file open, and the test still sees the run end.
    """
    workspace = make_workspace(tmp_path)
    command = [str(CLI), "run", "Use the MCP tools.", "--workspace", str(workspace)]
    with (tmp_path / "stderr.txt").open("w") as stderr:
        return subprocess.Popen(
            [*command, *map(str, options)],
            env=make_env(llm, **env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
        )


def make_env(llm: MockLLM, **env: str | Path) -> dict[str, str]:
    """Returns the environment of a CLI run with the scripted LLM.

    It leaves out the tracing and LLM settings of the test process.
    """
    base = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(_OWN_PREFIXES)
    }
    settings = {
        "LLM_MODEL": "openai/gpt-4o-mini",
        "LLM_API_KEY": "unused",
        "LLM_BASE_URL": llm.base_url,
        **{key: str(value) for key, value in env.items()},
    }
    return base | settings


def read_stderr(tmp_path: Path) -> str:
    return (tmp_path / "stderr.txt").read_text()
