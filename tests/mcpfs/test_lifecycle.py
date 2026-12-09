"""lattice-agent run mounts the MCP servers when the agent starts, and unmounts
them when the agent stops.

The tests drive the real CLI with a scripted LLM. The agent runs MCP tools from
the mount with its terminal. After the run, the mount and the processes of
mcpfs and of the dummy server are gone: also when Ctrl-C, SIGTERM, or SIGKILL
stops the harness, when a stop comes before the mount is ready, when mcpfs
stops during the run, and when no server starts.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

import pytest
from mock_llm import MockLLM, ToolCall
from probes import find_processes

from lattice_agent import mcpfs
from lattice_agent.mcpfs import is_mounted

pytestmark = pytest.mark.mcpfs

CLI: Final = Path(sys.executable).parent / "lattice-agent"
_EXIT_USAGE: Final = 2
_SIGTERM_EXIT: Final = 128 + signal.SIGTERM
_WAIT_TIMEOUT_S: Final = 120.0
# Time for mcpfs to stop by itself: the harness cannot wait for it after SIGKILL.
_STOP_TIMEOUT_S: Final = 15.0
# Longer than the CLI needs to stop, so that a second signal cannot cut its
# teardown short.
_RESEND_INTERVAL_S: Final = 20.0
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
    """The agent uses the mount while it runs, and the mount ends with the run.

    A server that does not start does not stop the run. mcpfs logs which
    servers started and which failed, and when the mount is ready.
    """
    name = f"run-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    workspace = _make_workspace(tmp_path)
    command = (
        f"ls {root}/tools | wc -l > count.txt && "
        f"{root}/tools/add --first 2 --second 3 > sum.json"
    )
    use_tools = ToolCall("terminal", {"command": command, "summary": "use MCP"})
    llm = start_llm([use_tools, _FINISH])
    broken = mcpfs.StdioServer(command=str(tmp_path / "no-such-server"))
    config = _write_config(tmp_path, {"dummy": make_dummy(name), "broken": broken})

    run = _run_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)

    assert run.returncode == 0, run.stderr[-4000:]
    assert "mcpfs: server dummy started\n" in run.stderr
    assert "mcpfs: server broken failed to start (degraded): " in run.stderr
    assert f"mcpfs-fusefs: mounted at {root.resolve()}\n" in run.stderr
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
    root = tmp_path / "mcp mount"  # The mount table writes the space as \040.
    llm = start_llm([_SLEEP, _FINISH])
    config = _write_config(tmp_path, {"dummy": make_dummy(name)})
    process = _start_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)
    try:
        _await_agent(llm, process)
        assert is_mounted(root)
        assert len(find_processes(name)) >= 2  # mcpfs and the dummy server
        _stop_cli(process, signum)
    finally:
        process.kill()
        process.communicate(timeout=_WAIT_TIMEOUT_S)

    assert process.returncode != 0, _read_stderr(tmp_path)[-4000:]
    if signum is signal.SIGTERM:
        assert process.returncode == _SIGTERM_EXIT
    _assert_stopped(root, name)


def test_killed_harness(
    fusefs: str,
    make_dummy: Callable[..., mcpfs.StdioServer],
    start_llm: StartLLM,
    tmp_path: Path,
) -> None:
    """After SIGKILL of the harness, mcpfs gets SIGTERM, and it unmounts."""
    name = f"kill-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    llm = start_llm([_SLEEP, _FINISH])
    config = _write_config(tmp_path, {"dummy": make_dummy(name)})
    process = _start_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)
    try:
        _await_agent(llm, process)
        assert is_mounted(root)
    finally:
        process.kill()  # SIGKILL: the harness cannot unmount.
        process.communicate(timeout=_WAIT_TIMEOUT_S)

    _assert_stopped(root, name, wait_s=_STOP_TIMEOUT_S)


def test_stopped_mcpfs(
    fusefs: str,
    make_dummy: Callable[..., mcpfs.StdioServer],
    start_llm: StartLLM,
    tmp_path: Path,
) -> None:
    """When mcpfs gets SIGTERM during the run, it unmounts by itself."""
    name = f"term-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    llm = start_llm([_SLEEP, _FINISH])
    config = _write_config(tmp_path, {"dummy": make_dummy(name)})
    process = _start_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)
    try:
        _await_agent(llm, process)
        [fusefs_pid] = find_processes(_mcpfs_marker(root))
        os.kill(fusefs_pid, signal.SIGTERM)
        _assert_stopped(root, name, wait_s=_STOP_TIMEOUT_S)
        assert process.poll() is None  # The harness runs, so mcpfs unmounted.
        _stop_cli(process, signal.SIGTERM)
    finally:
        process.kill()
        process.communicate(timeout=_WAIT_TIMEOUT_S)

    assert process.returncode == _SIGTERM_EXIT, _read_stderr(tmp_path)[-4000:]
    _assert_stopped(root, name)


def test_killed_mcpfs(
    fusefs: str,
    make_dummy: Callable[..., mcpfs.StdioServer],
    start_llm: StartLLM,
    tmp_path: Path,
) -> None:
    """When mcpfs gets SIGKILL, the harness removes the dead mount after the run."""
    name = f"dead-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    llm = start_llm([_SLEEP, _FINISH])
    config = _write_config(tmp_path, {"dummy": make_dummy(name)})
    process = _start_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)
    try:
        _await_agent(llm, process)
        [fusefs_pid] = find_processes(_mcpfs_marker(root))
        os.kill(fusefs_pid, signal.SIGKILL)
        _await(lambda: not os.path.ismount(root), "mcpfs did not stop")
        assert is_mounted(root)  # The kernel keeps the mount of the dead mcpfs.
        _stop_cli(process, signal.SIGTERM)
    finally:
        process.kill()
        process.communicate(timeout=_WAIT_TIMEOUT_S)

    assert process.returncode == _SIGTERM_EXIT, _read_stderr(tmp_path)[-4000:]
    _assert_stopped(root, name)


def test_stop_before_mount(
    fusefs: str,
    make_dummy: Callable[..., mcpfs.StdioServer],
    start_llm: StartLLM,
    tmp_path: Path,
) -> None:
    """A stop before the mount is ready stops mcpfs and the server that it started."""
    name = f"slow-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    llm = start_llm([_FINISH])
    slow = make_dummy(name, delay_s=_WAIT_TIMEOUT_S)
    config = _write_config(tmp_path, {"slow": slow})
    process = _start_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mount", root)
    try:
        # mcpfs and the dummy server both have the server name in their args.
        _await(lambda: len(find_processes(name)) >= 2, "the server did not start")
        assert not is_mounted(root)
        _stop_cli(process, signal.SIGTERM)
    finally:
        process.kill()
        process.communicate(timeout=_WAIT_TIMEOUT_S)

    assert process.returncode == _SIGTERM_EXIT, _read_stderr(tmp_path)[-4000:]
    assert llm.requests == []
    _assert_stopped(root, name)


def test_stop_as_mount_starts(
    fusefs: str, make_dummy: Callable[..., mcpfs.StdioServer], tmp_path: Path
) -> None:
    """A stop that comes after mcpfs mounts, before the harness sees it, unmounts.

    A thread sends Ctrl-C (SIGINT) as soon as the mount table has the mount.
    The harness reads the mount table less often, so the stop nearly always
    comes first.
    """
    name = f"race-{uuid.uuid4().hex[:8]}"
    root = tmp_path / "mcp"
    watcher = threading.Thread(target=_interrupt_on_mount, args=(root,))
    watcher.start()
    try:
        with (
            pytest.raises(KeyboardInterrupt),
            mcpfs.mount({"dummy": make_dummy(name)}, root),
        ):
            # The stop came after the harness saw the mount, so it comes here.
            time.sleep(_WAIT_TIMEOUT_S)
    finally:
        watcher.join()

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
    assert (
        "lattice-agent: mcpfs stopped with exit code 1 before it mounted the MCP "
        "servers broken. The mcpfs errors are above."
    ) in run.stderr
    assert run.stdout == ""
    assert llm.requests == []
    _assert_stopped(root, str(missing))


def _assert_stopped(root: Path, server_name: str, wait_s: float = 0.0) -> None:
    """Asserts that the mount and the processes of mcpfs and the server are gone.

    wait_s gives time to a stop that the harness did not wait for.
    """
    deadline = time.monotonic() + wait_s
    while _list_leftovers(root, server_name) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _list_leftovers(root, server_name) == []


def _list_leftovers(root: Path, server_name: str) -> list[str]:
    pids = find_processes(_mcpfs_marker(root)) + find_processes(server_name)
    leftovers = [f"process {pid}" for pid in pids]
    if is_mounted(root):
        leftovers.append(f"mount at {root}")
    return leftovers


def _mcpfs_marker(root: Path) -> str:
    """Returns a part of the mcpfs args that the args of the harness do not have."""
    return " ".join(mcpfs.build_args({}, root))


def _stop_cli(process: subprocess.Popen[str], signum: signal.Signals) -> None:
    """Sends signum to the CLI until it stops.

    Python ignores the exception that a signal handler raises while a finalizer
    runs, and the terminal of the agent runs many finalizers. So one signal can
    be lost, and a second signal stops the CLI, as a second Ctrl-C does.
    """
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while process.poll() is None:
        assert time.monotonic() < deadline, "the CLI did not stop"
        process.send_signal(signum)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=_RESEND_INTERVAL_S)


def _interrupt_on_mount(root: Path) -> None:
    """Sends Ctrl-C (SIGINT) to the tests as soon as the mount table has root."""
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not is_mounted(root):
        if time.monotonic() > deadline:
            return
        time.sleep(0.001)
    os.kill(os.getpid(), signal.SIGINT)


def _await(condition: Callable[[], bool], error: str) -> None:
    deadline = time.monotonic() + _STOP_TIMEOUT_S
    while not condition():
        assert time.monotonic() < deadline, error
        time.sleep(0.1)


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
