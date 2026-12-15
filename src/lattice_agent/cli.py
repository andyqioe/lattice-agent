"""Command line entry point of lattice-agent."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import os
import signal
import sys
import tempfile
from enum import StrEnum
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Final, NoReturn, assert_never

from lattice_agent import canvas, mcp_config, mcpfs, tracing
from lattice_agent.mcp_config import Server

if TYPE_CHECKING:
    from lattice_agent import harness

_EXIT_FINISHED = 0
_EXIT_STOPPED = 1
_EXIT_USAGE = 2
# The step limit of OpenHands.
_DEFAULT_MAX_STEPS: Final = 500


class _McpMode(StrEnum):
    """How the agent reaches the MCP servers of --mcp-config."""

    # mcpfs mounts the servers as files, and the agent runs the tools with its
    # terminal.
    MCPFS = "mcpfs"
    # The agent connects to the servers as an MCP client. Every LLM request
    # lists all the tools of the servers.
    NATIVE = "native"


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        tracing.configure(os.environ)
    except tracing.TracingError as error:
        return _fail(str(error))
    return args.handler(args)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="lattice-agent")
    commands = parser.add_subparsers(required=True)
    run = commands.add_parser("run", help="run the agent on one task")
    run.add_argument("task", help="what the agent must do")
    run.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="directory the agent works in (default: current directory)",
    )
    run.add_argument("--user-id", help="user to record on the trace")
    run.add_argument(
        "--mcp-config",
        type=Path,
        help="JSON file with the mcpServers that the agent can use",
    )
    # The choices are strings, so that argparse names them in its errors. _run
    # converts them to the enums.
    run.add_argument(
        "--mcp-mode",
        choices=list(_McpMode),
        default=_McpMode.MCPFS,
        help="how the agent reaches the MCP servers: mcpfs mounts them as files, "
        "and native connects the agent to them as an MCP client (default: mcpfs)",
    )
    run.add_argument(
        "--mcp-search",
        choices=list(mcpfs.SearchMode),
        help="tool search that the agent uses, with --mcp-mode mcpfs "
        "(default: literal)",
    )
    run.add_argument(
        "--mcp-mount",
        type=Path,
        help="directory to mount the MCP servers at, with --mcp-mode mcpfs "
        "(default: a new temporary directory)",
    )
    run.add_argument(
        "--max-steps",
        type=_parse_count,
        default=_DEFAULT_MAX_STEPS,
        help="stop the agent after this number of steps, one LLM call each "
        f"(default: {_DEFAULT_MAX_STEPS})",
    )
    run.set_defaults(handler=_run)
    chat = commands.add_parser(
        "canvas", help="chat with the agent in Agent Canvas, the OpenHands UI"
    )
    chat.add_argument(
        "--user-id",
        default=getpass.getuser(),
        help="user to record on the traces (default: your OS user name)",
    )
    chat.add_argument(
        "--tenant",
        default=canvas.DEFAULT_TENANT,
        help=f"tenant to record on the traces (default: {canvas.DEFAULT_TENANT})",
    )
    chat.add_argument(
        "--port",
        type=int,
        default=canvas.DEFAULT_PORT,
        help=f"port of the Agent Canvas UI (default: {canvas.DEFAULT_PORT})",
    )
    chat.set_defaults(handler=_canvas)
    return parser.parse_args(argv)


def _run(args: argparse.Namespace) -> int:
    # harness imports openhands.sdk, so it must load after tracing.configure().
    from lattice_agent import harness

    mode = _McpMode(args.mcp_mode)
    search = mcpfs.SearchMode(args.mcp_search or mcpfs.SearchMode.LITERAL)
    has_mount_flags = args.mcp_search is not None or args.mcp_mount is not None
    if has_mount_flags and mode is not _McpMode.MCPFS:
        return _fail("--mcp-search and --mcp-mount work only with --mcp-mode mcpfs")
    try:
        llm = harness.load_llm(os.environ)
        metadata = tracing.read_metadata(os.environ)
        servers = mcp_config.load_config(args.mcp_config) if args.mcp_config else {}
    except (
        harness.HarnessError,
        tracing.TracingError,
        mcp_config.ConfigError,
    ) as error:
        return _fail(str(error))
    # A stop request then unwinds the run as Ctrl-C does, so the MCP servers
    # unmount before the process exits.
    signal.signal(signal.SIGTERM, _exit_on_signal)
    # stdout carries only the outcome, so that callers can parse it.
    # The agent prints its progress to stdout, so the CLI sends it to stderr.
    with contextlib.redirect_stdout(sys.stderr), contextlib.ExitStack() as stack:
        try:
            tools = _connect_tools(stack, servers, mode, search, args.mcp_mount)
        except mcpfs.McpfsError as error:
            return _fail(str(error))
        outcome = harness.run_task(
            args.task,
            args.workspace.resolve(),
            llm,
            args.user_id,
            metadata,
            tools,
            args.max_steps,
        )
        tracing.flush()
    print(outcome.to_json())
    return _EXIT_FINISHED if outcome.is_finished else _EXIT_STOPPED


def _connect_tools(
    stack: contextlib.ExitStack,
    servers: dict[str, Server],
    mode: _McpMode,
    search: mcpfs.SearchMode,
    mountpoint: Path | None,
) -> harness.McpTools | None:
    """Returns how the agent reaches the MCP servers, if there are servers.

    In mcpfs mode, the servers stay mounted until the stack closes.
    """
    from lattice_agent import harness

    if not servers:
        return None
    match mode:
        case _McpMode.MCPFS:
            root = _mount_servers(stack, servers, mountpoint)
            return harness.MountedTools(root, search)
        case _McpMode.NATIVE:
            return harness.NativeTools(servers)
        case _:
            assert_never(mode)


def _mount_servers(
    stack: contextlib.ExitStack,
    servers: dict[str, Server],
    mountpoint: Path | None,
) -> Path:
    """Mounts the MCP servers until the stack closes, and returns the mount root."""
    if mountpoint is None:
        temp_dir = tempfile.TemporaryDirectory(
            prefix="lattice-mcp-", ignore_cleanup_errors=True
        )
        mountpoint = Path(stack.enter_context(temp_dir))
    root = mountpoint.absolute()
    stack.enter_context(mcpfs.mount(servers, root))
    return root


def _parse_count(text: str) -> int:
    """Converts a flag value to a whole number of 1 or more."""
    error = argparse.ArgumentTypeError(
        f"expected a whole number of 1 or more, got {text!r}"
    )
    try:
        count = int(text)
    except ValueError:
        raise error from None
    if count < 1:
        raise error
    return count


def _exit_on_signal(signum: int, _frame: FrameType | None) -> NoReturn:
    raise SystemExit(128 + signum)


def _canvas(args: argparse.Namespace) -> int:
    settings = canvas.CanvasSettings(
        user_id=args.user_id, tenant=args.tenant, port=args.port
    )
    try:
        canvas.start(settings)
    except (canvas.CanvasError, tracing.TracingError) as error:
        return _fail(str(error))


def _fail(message: str) -> int:
    print(f"lattice-agent: {message}", file=sys.stderr)
    return _EXIT_USAGE
