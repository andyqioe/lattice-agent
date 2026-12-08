"""Command line entry point of lattice-agent."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path

from lattice_agent import tracing

_EXIT_FINISHED = 0
_EXIT_STOPPED = 1
_EXIT_USAGE = 2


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
    run.set_defaults(handler=_run)
    return parser.parse_args(argv)


def _run(args: argparse.Namespace) -> int:
    # harness imports openhands.sdk, so it must load after tracing.configure().
    from lattice_agent import harness

    try:
        llm = harness.load_llm(os.environ)
    except harness.HarnessError as error:
        return _fail(str(error))
    # stdout carries only the outcome, so that callers can parse it.
    # The agent prints its progress to stdout, so the CLI sends it to stderr.
    with contextlib.redirect_stdout(sys.stderr):
        outcome = harness.run_task(
            args.task, args.workspace.resolve(), llm, args.user_id
        )
        tracing.flush()
    print(outcome.to_json())
    return _EXIT_FINISHED if outcome.is_finished else _EXIT_STOPPED


def _fail(message: str) -> int:
    print(f"lattice-agent: {message}", file=sys.stderr)
    return _EXIT_USAGE
