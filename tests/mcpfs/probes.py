"""Probes for the mcpfs tests: run a command, find processes, find mounts.

The probes read /proc, so they work only on Linux, as mcpfs does.
"""

from __future__ import annotations

import codecs
import subprocess
from pathlib import Path
from typing import Final

_PROC: Final = Path("/proc")
_MOUNTS: Final = _PROC / "self" / "mounts"


def run_command(
    program: Path, *args: str, stdin: str = ""
) -> subprocess.CompletedProcess[str]:
    """Runs a command with stdin as its input.

    The input is never a terminal, so a tool with no options never waits for
    typed JSON.
    """
    return subprocess.run(
        [str(program), *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def find_processes(marker: str) -> list[int]:
    """Returns the ids of the running processes with marker in their arguments."""
    return [pid for pid, args in _read_commands() if marker in args]


def is_mounted(path: Path) -> bool:
    """Tells if path is a mount point, also when its FUSE daemon has died.

    os.path.ismount() is false for the mount of a dead daemon, because the
    mount point then cannot be read.
    """
    return str(path) in _read_mount_points()


def _read_mount_points() -> set[str]:
    # The second field is the mount point, with octal escapes such as \040.
    lines = _MOUNTS.read_text().splitlines()
    return {codecs.decode(line.split()[1], "unicode_escape") for line in lines}


def _read_commands() -> list[tuple[int, str]]:
    commands = []
    for entry in _PROC.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            args = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
        except OSError:
            continue  # The process stopped while this function read /proc.
        commands.append((int(entry.name), args.decode(errors="replace")))
    return commands
