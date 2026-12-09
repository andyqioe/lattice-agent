"""Mounts MCP servers as files for the agent, with mcpfs.

mcpfs (https://github.com/andyqioe/mcpfs) shows MCP servers as a read-only FUSE
filesystem: each tool is an executable script, and each resource and skill is a
file. The harness mounts the servers of an MCP config before the agent starts,
and it unmounts them after the agent stops, so the agent can find and run the
MCP tools with its terminal.

mcpfs runs only on Linux with FUSE 3. The harness needs the mcpfs-fusefs binary
of the mcpfs branch integrate/partial-mount-and-timeouts on PATH, and setpriv
from util-linux.

This module does not import openhands.sdk.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError

_FUSEFS: Final = "mcpfs-fusefs"
_FUSERMOUNT: Final = "fusermount3"
_SETPRIV: Final = "setpriv"
_STDIO_URI: Final = "stdio://"
# mcpfs gives each server 120 s to connect and 120 s to list its catalog, and it
# starts all the servers at the same time.
_MOUNT_TIMEOUT_S: Final = 250.0
_STOP_TIMEOUT_S: Final = 10.0
_POLL_INTERVAL_S: Final = 0.1
_INSTALL_HINTS: Final = {
    _FUSEFS: "build mcpfs and add its target/release directory to PATH",
    _FUSERMOUNT: "mcpfs needs Linux with FUSE 3 (the fuse3 package)",
    _SETPRIV: "install util-linux 2.33 or later",
}
_MOUNT_TABLE: Final = Path("/proc/self/mounts")
# The mount table writes a space, a tab, a newline, and a backslash in a path
# as an octal escape, such as \040.
_OCTAL_ESCAPE: Final = re.compile(rb"\\([0-7]{3})")
_MOUNT_HINT: Final = """\
MCP servers are mounted as files at {root}.
- Each MCP tool is a command in {root}/tools.
- To find a tool, run `{root}/search --tools WORDS`.
- To read how to call a tool, run `{root}/tools/NAME --help`.
- To call a tool, run `{root}/tools/NAME --option VALUE` or \
`{root}/tools/NAME '{{"option": VALUE}}'`.
- Each server has a directory {root}/SERVER. If a server did not start, \
{root}/SERVER/error.txt tells why."""


class McpfsError(RuntimeError):
    """mcpfs cannot mount the MCP servers."""


class _ServerBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    # mcpfs cancels a tool call or a resource read after this time.
    # mcpfs uses 5 s when the config does not set a time.
    timeout_s: PositiveInt | None = None


class StdioServer(_ServerBase):
    """An MCP server that mcpfs starts as a local command and talks to on stdio."""

    command: str
    args: tuple[str, ...] = ()


class HttpServer(_ServerBase):
    """An MCP server at a Streamable HTTP endpoint."""

    url: str


type Server = StdioServer | HttpServer


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    servers: dict[str, Server] = Field(alias="mcpServers", min_length=1)


def load_config(path: Path) -> dict[str, Server]:
    """Reads the servers of an MCP config file.

    The file is JSON with the mcpServers object of other MCP clients:
    {"mcpServers": {"NAME": {"command": "...", "args": [...]}}} for a local
    server, or {"mcpServers": {"NAME": {"url": "https://..."}}} for an HTTP
    server. Each server can also set "timeout_s".

    Raises:
        McpfsError: The file cannot be read, or it is not a valid config.
    """
    try:
        config = _Config.model_validate_json(path.read_bytes())
    except OSError as error:
        raise McpfsError(f"cannot read the MCP config: {error}") from error
    except ValidationError as error:
        raise McpfsError(
            f"{path} is not a valid MCP config: {_format_errors(error)}"
        ) from error
    return dict(config.servers)


def build_args(servers: Mapping[str, Server], mountpoint: Path) -> list[str]:
    """Returns the mcpfs-fusefs arguments that mount the servers at mountpoint.

    Each server gets a directory of its own, also when it is the only server.
    A server that does not start does not stop the others: mcpfs shows its
    error in NAME/error.txt. The mount fails only when no server starts.
    """
    args = ["mount", str(mountpoint), "--allow-partial-mount"]
    for name, server in servers.items():
        args += _build_server_args(name, server)
    return args


def describe_mount(root: Path) -> str:
    """Returns the instructions that tell the agent how to use the mount."""
    return _MOUNT_HINT.format(root=root)


def is_mounted(path: Path) -> bool:
    """Tells if the mount table has a mount at path, also a dead FUSE mount.

    os.path.ismount() is false for the mount of a FUSE daemon that has
    stopped, because the mount point then cannot be read.
    """
    target = os.fsencode(os.path.realpath(path))
    with _MOUNT_TABLE.open("rb") as table:
        return any(_decode_path(line.split()[1]) == target for line in table)


@contextlib.contextmanager
def mount(servers: Mapping[str, Server], mountpoint: Path) -> Iterator[None]:
    """Mounts the servers at mountpoint until the block ends.

    When the block starts, the mount shows the catalog of each server. When the
    block ends, also with an exception, the harness stops mcpfs, and waits
    until the mount, mcpfs, and the servers that mcpfs started are gone.

    mcpfs logs to stderr which servers started and which failed, and when the
    mount is ready.

    Raises:
        McpfsError: mcpfs is not installed, or it cannot mount the servers.
    """
    fusefs = _require_command(_FUSEFS)
    setpriv = _require_command(_SETPRIV)
    fusermount = _require_command(_FUSERMOUNT)
    if is_mounted(mountpoint):
        raise McpfsError(f"{mountpoint} is already a mount point")
    mountpoint.mkdir(parents=True, exist_ok=True)
    # If the harness dies, also from SIGKILL, mcpfs gets SIGTERM. The signal
    # comes when the thread that starts mcpfs ends, and that thread is in this
    # block until the block ends.
    parent_death = [setpriv, "--pdeathsig", "TERM", "--"]
    process = subprocess.Popen(
        [*parent_death, fusefs, *build_args(servers, mountpoint)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        # Ctrl-C in a terminal then stops only the harness, and the harness
        # stops mcpfs.
        start_new_session=True,
    )
    try:
        _await_mount(process, mountpoint, ", ".join(servers))
        yield
    finally:
        _teardown(process, fusermount, mountpoint)


def _build_server_args(name: str, server: Server) -> list[str]:
    timeout_args = (
        ["--request-timeout", str(server.timeout_s)] if server.timeout_s else []
    )
    match server:
        case HttpServer():
            return ["--server", name, server.url, *timeout_args]
        case StdioServer():
            command = [server.command, *server.args]
            return ["--server", name, _STDIO_URI, *timeout_args, "--command", *command]


def _await_mount(
    process: subprocess.Popen[bytes], mountpoint: Path, names: str
) -> None:
    """Waits until mcpfs has listed the catalog of each server and mounted it.

    names is the list of server names that the errors show.
    """
    deadline = time.monotonic() + _MOUNT_TIMEOUT_S
    while not is_mounted(mountpoint):
        status = process.poll()
        if status is not None:
            raise McpfsError(
                f"mcpfs stopped with exit code {status} before it mounted the MCP "
                f"servers {names}. The mcpfs errors are above."
            )
        if time.monotonic() > deadline:
            raise McpfsError(
                f"mcpfs did not mount the MCP servers {names} in "
                f"{_MOUNT_TIMEOUT_S:.0f} s"
            )
        time.sleep(_POLL_INTERVAL_S)


def _teardown(
    process: subprocess.Popen[bytes], fusermount: str, mountpoint: Path
) -> None:
    """Stops mcpfs, and removes the mount if mcpfs did not remove it.

    On SIGTERM, mcpfs unmounts and stops its servers, also when the mount is
    not ready yet. The harness unmounts only a mount that mcpfs left behind,
    for example after SIGKILL. The same steps run after a stop request that
    comes before the harness sees the mount.
    """
    process.terminate()
    _stop(process, timeout_s=_STOP_TIMEOUT_S)
    if is_mounted(mountpoint):
        _unmount(fusermount, mountpoint)


def _unmount(fusermount: str, mountpoint: Path) -> None:
    # A lazy unmount also works when a process still uses the mount, and on the
    # dead mount of a killed mcpfs.
    command = [fusermount, "-u", "-z", "--", str(mountpoint)]
    run = subprocess.run(command, capture_output=True, text=True, check=False)
    if run.returncode != 0:
        print(
            f"lattice-agent: cannot unmount {mountpoint}: {run.stderr.strip()}",
            file=sys.stderr,
        )


def _stop(process: subprocess.Popen[bytes], timeout_s: float) -> None:
    """Waits for mcpfs to stop, and kills it and its servers after timeout_s."""
    try:
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        # mcpfs leads its own process group, which also holds its stdio servers.
        # The group stays until wait() reaps mcpfs, so the kill cannot reach
        # another process group.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def _decode_path(field: bytes) -> bytes:
    return _OCTAL_ESCAPE.sub(lambda escape: bytes([int(escape[1], 8)]), field)


def _require_command(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise McpfsError(f"{name} is not on PATH: {_INSTALL_HINTS[name]}")
    return path


def _format_errors(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, detail['loc'])) or 'file'}: {detail['msg']}"
        for detail in error.errors()
    )
