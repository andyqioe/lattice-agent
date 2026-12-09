"""lattice-agent run mounts the MCP servers when the agent starts, and unmounts
them when the agent stops.

The tests drive the real CLI with a scripted LLM. The agent runs MCP tools from
the mount with its terminal. After the run, the mount and the processes of
mcpfs and of the dummy server are gone: also when Ctrl-C or SIGTERM stops the
agent, and when no server starts.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

import pytest
from mock_llm import MockLLM, ToolCall
from probes import find_processes, is_mounted

from lattice_agent import mcpfs

pytestmark = pytest.mark.mcpfs

CLI: Final = Path(sys.executable).parent / "lattice-agent"
_EXIT_USAGE: Final = 2
_SIGTERM_EXIT: Final = 128 + signal.SIGTERM
_WAIT_TIMEOUT_S: Final = 120.0
_FINISH: Final = ToolCall("finish", {"message": "done"})
_SLEEP: Final = ToolCall("terminal", {"command": "sleep 60", "summary": "wait"})

type StartLLM = Callable[[list[ToolCall]], MockLLM]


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


def test_run_mounts(
    fusefs: str,
    make_dummy: Callable[..., mcpfs.StdioServer],
    start_llm: StartLLM,
    tmp_path: Path,
) -> None:
    """The agent uses the mount while it runs, and the mount ends with the run."""
    name = f"run-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    workspace = _make_workspace(tmp_path)
    command = (
        f"ls {root}/tools | wc -l > count.txt && "
        f"{root}/tools/add --first 2 --second 3 > sum.json"
    )
    use_tools = ToolCall("terminal", {"command": command, "summary": "use MCP"})
    llm = start_llm([use_tools, _FINISH])
    config = _write_config(tmp_path, {"dummy": make_dummy(name)})

    run = _run_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)

    assert run.returncode == 0, run.stderr[-4000:]
    assert json.loads(run.stdout)["status"] == "finished"
    assert (workspace / "count.txt").read_text().strip() == "50"
    assert json.loads((workspace / "sum.json").read_text()) == {"result": 5}
    system_prompt = json.dumps(llm.requests[0]["messages"][0])
    assert f"MCP servers are mounted as files at {root}." in system_prompt
    _assert_stopped(root, name)
    assert os.listdir(root) == []


def test_run_temp_mount(
    fusefs: str,
    make_dummy: Callable[..., mcpfs.StdioServer],
    start_llm: StartLLM,
    tmp_path: Path,
) -> None:
    """With no --mcp-mount, the run mounts in a new temporary directory."""
    name = f"temp-{uuid.uuid4().hex[:8]}"
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    llm = start_llm([_FINISH])
    config = _write_config(tmp_path, {"dummy": make_dummy(name)})

    run = _run_cli(llm, tmp_path, "--mcp-config", config, TMPDIR=temp_dir)

    assert run.returncode == 0, run.stderr[-4000:]
    system_prompt = json.dumps(llm.requests[0]["messages"][0])
    hint = f"MCP servers are mounted as files at {temp_dir}/lattice-mcp-"
    assert hint in system_prompt
    assert not list(temp_dir.glob("lattice-mcp-*"))
    assert not find_processes(name)


@pytest.mark.parametrize(
    "signum", [signal.SIGINT, signal.SIGTERM], ids=["sigint", "sigterm"]
)
def test_stop_unmounts(
    fusefs: str,
    make_dummy: Callable[..., mcpfs.StdioServer],
    start_llm: StartLLM,
    tmp_path: Path,
    signum: signal.Signals,
) -> None:
    """Ctrl-C (SIGINT) or SIGTERM stops the agent, and the harness unmounts."""
    name = f"stop-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    llm = start_llm([_SLEEP, _FINISH])
    config = _write_config(tmp_path, {"dummy": make_dummy(name)})
    process = _start_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)
    try:
        _await_agent(llm, process)
        assert is_mounted(root)
        assert len(find_processes(name)) >= 2  # mcpfs and the dummy server
        process.send_signal(signum)
        process.wait(timeout=_WAIT_TIMEOUT_S)
    finally:
        process.kill()
        process.communicate(timeout=_WAIT_TIMEOUT_S)

    assert process.returncode != 0, _read_stderr(tmp_path)[-4000:]
    if signum is signal.SIGTERM:
        assert process.returncode == _SIGTERM_EXIT
    _assert_stopped(root, name)


def test_failed_mount(fusefs: str, start_llm: StartLLM, tmp_path: Path) -> None:
    """When no server starts, the agent does not start."""
    root = tmp_path / "mcp"
    missing = tmp_path / "no-such-server"
    llm = start_llm([_FINISH])
    broken = mcpfs.StdioServer(command=str(missing))
    config = _write_config(tmp_path, {"broken": broken})

    run = _run_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)

    assert run.returncode == _EXIT_USAGE
    assert "all MCP servers failed to start" in run.stderr
    assert "lattice-agent: mcpfs stopped with exit code 1" in run.stderr
    assert run.stdout == ""
    assert llm.requests == []
    _assert_stopped(root, str(missing))


def _assert_stopped(root: Path, server_name: str) -> None:
    assert not is_mounted(root)
    assert not find_processes(str(root))  # mcpfs has the mountpoint in its args
    assert not find_processes(server_name)


def _make_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    return workspace


def _write_config(tmp_path: Path, servers: dict[str, mcpfs.Server]) -> Path:
    entries = {
        name: server.model_dump(mode="json", exclude_none=True)
        for name, server in servers.items()
    }
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": entries}))
    return config


def _await_agent(llm: MockLLM, process: subprocess.Popen[str]) -> None:
    """Waits until the agent has asked the LLM for its first step."""
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not llm.requests:
        assert process.poll() is None, "the CLI stopped before the agent started"
        assert time.monotonic() < deadline, "the agent did not call the LLM"
        time.sleep(0.1)


def _run_cli(
    llm: MockLLM, tmp_path: Path, *options: str | Path, **env: str | Path
) -> subprocess.CompletedProcess[str]:
    process = _start_cli(llm, tmp_path, *options, **env)
    try:
        stdout, _ = process.communicate(timeout=_WAIT_TIMEOUT_S)
    finally:
        process.kill()
    stderr = _read_stderr(tmp_path)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def _start_cli(
    llm: MockLLM, tmp_path: Path, *options: str | Path, **env: str | Path
) -> subprocess.Popen[str]:
    """Starts a run of the CLI in the workspace of tmp_path.

    stderr goes to a file. A process that the run leaves behind can keep the
    file open, and the test still sees the run end.
    """
    base = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("OTEL_", "LMNR_", "LLM_"))
    }
    settings = {
        "LLM_MODEL": "openai/gpt-4o-mini",
        "LLM_API_KEY": "unused",
        "LLM_BASE_URL": llm.base_url,
        **{key: str(value) for key, value in env.items()},
    }
    workspace = _make_workspace(tmp_path)
    command = [str(CLI), "run", "Use the MCP tools.", "--workspace", str(workspace)]
    with (tmp_path / "stderr.txt").open("w") as stderr:
        return subprocess.Popen(
            [*command, *map(str, options)],
            env=base | settings,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
        )


def _read_stderr(tmp_path: Path) -> str:
    return (tmp_path / "stderr.txt").read_text()
