"""The ioctl invoke CLI of mcpfs calls the tools of a mount that the harness makes.

`mcpfs-fusefs invoke TOOL [--pretty] [JSON | -]` sends the arguments to the
mounted tool file with the APPEND ioctl, runs the call with RUN, and reads the
result with NEXT. The tool scripts call the same CLI with their named options.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Final

import pytest
from probes import run_command

from lattice_agent import mcpfs
from lattice_agent.mcp_config import StdioServer

pytestmark = pytest.mark.mcpfs

# One ioctl frame holds 4,092 bytes of JSON, so these sizes need several frames.
_LARGE_SIZE: Final = 3 * 4096 + 100
_TIMEOUT_S: Final = 1


@pytest.fixture(scope="module")
def root(
    fusefs: str,
    make_dummy: Callable[..., StdioServer],
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Path]:
    servers = {
        "dummy": make_dummy(),
        "slow": make_dummy("slow", timeout_s=_TIMEOUT_S),
    }
    mountpoint = tmp_path_factory.mktemp("invoke") / "mcp"
    with mcpfs.mount(servers, mountpoint):
        yield mountpoint


@pytest.fixture(scope="module")
def tools(root: Path) -> Path:
    return root / "dummy" / "tools"


def test_invoke_json(fusefs: str, tools: Path) -> None:
    run = _invoke(fusefs, tools / "add", '{"first": 2, "second": 3}')

    assert run.returncode == 0, run.stderr
    assert run.stdout == '{"result":5}\n'


def test_invoke_stdin(fusefs: str, tools: Path) -> None:
    run = _invoke(fusefs, tools / "add", "-", stdin='{"first": 2, "second": 3}')

    assert run.returncode == 0, run.stderr
    assert run.stdout == '{"result":5}\n'


def test_invoke_pretty(fusefs: str, tools: Path) -> None:
    run = _invoke(fusefs, tools / "split_text", "--pretty", '{"text": "a b"}')

    assert run.returncode == 0, run.stderr
    assert run.stdout == '{\n  "result": [\n    "a",\n    "b"\n  ]\n}\n'


def test_invoke_text(fusefs: str, tools: Path) -> None:
    """A plain text result prints as it is, with no JSON quotes."""
    reverse = _invoke(fusefs, tools / "reverse_text", '{"text": "abc"}')
    lines = _invoke(fusefs, tools / "make_lines", '{"count": 3}')

    assert reverse.stdout == "cba"
    assert lines.stdout == "line 1\nline 2\nline 3\n"


def test_invoke_error(fusefs: str, tools: Path) -> None:
    run = _invoke(fusefs, tools / "fail_always", '{"reason": "boom"}')

    assert run.returncode == 1
    result = json.loads(run.stdout)
    assert result["isError"] is True
    assert "boom" in result["content"][0]["text"]


def test_invoke_rejects_input(fusefs: str, tools: Path) -> None:
    not_json = _invoke(fusefs, tools / "add", "not json")
    not_object = _invoke(fusefs, tools / "add", "[1, 2]")

    assert not_json.returncode == 1
    assert "expected a JSON object" in not_json.stderr
    assert not_object.returncode == 1
    assert "expected a JSON object" in not_object.stderr


def test_invoke_rejects_files(fusefs: str, root: Path) -> None:
    """Only a tool file takes the invoke ioctls."""
    for path in [root / "search", root / "tools"]:
        run = _invoke(fusefs, path, "{}")

        assert run.returncode == 1
        assert "Inappropriate ioctl for device" in run.stderr


def test_invoke_frames(fusefs: str, tools: Path) -> None:
    """Large input takes several APPEND frames, and large output several NEXT frames."""
    text = "abcdefghij" * (_LARGE_SIZE // 10)
    echo = _invoke(fusefs, tools / "echo_text", json.dumps({"text": text}))
    payload = _invoke(fusefs, tools / "make_payload", json.dumps({"size": _LARGE_SIZE}))

    assert echo.returncode == 0, echo.stderr
    assert echo.stdout == text
    assert payload.returncode == 0, payload.stderr
    assert payload.stdout == "x" * _LARGE_SIZE


def test_invoke_parallel(fusefs: str, tools: Path) -> None:
    """Each open of a tool file has its own call state."""

    def add(first: int) -> str:
        arguments = json.dumps({"first": first, "second": 1000})
        return _invoke(fusefs, tools / "add", arguments).stdout

    with ThreadPoolExecutor(max_workers=8) as pool:
        sums = list(pool.map(add, range(16)))

    assert sums == [f'{{"result":{first + 1000}}}\n' for first in range(16)]


def test_invoke_timeout(fusefs: str, root: Path) -> None:
    """The per-server timeout of the config cancels a slow tool call."""
    sleep = root / "slow" / "tools" / "sleep_seconds"

    quick = _invoke(fusefs, sleep, '{"seconds": 0.1}')
    started = time.monotonic()
    slow = _invoke(fusefs, sleep, '{"seconds": 5}')
    elapsed_s = time.monotonic() - started

    assert quick.returncode == 0, quick.stderr
    assert quick.stdout == '{"result":"slept 0.1 s"}\n'
    assert slow.returncode == 1
    assert json.loads(slow.stdout) == {
        "error": {"message": f"request timeout after PT{_TIMEOUT_S}S"}
    }
    assert elapsed_s < 4


def test_script_options(tools: Path) -> None:
    """A tool script turns its named options into the JSON of an invoke."""
    cases = [
        (["add", "--first", "2", "--second=3"], '{"result":5}\n'),
        (["check_even", "--value", "4"], '{"result":true}\n'),
        (
            ["sort_numbers", "--numbers", "[3, 1, 2]", "--is_descending"],
            '{"result":[3.0,2.0,1.0]}\n',
        ),
        (
            ["merge_records", "--first", '{"a": 1}', "--second", '{"b": 2}'],
            '{"a":1,"b":2}\n',
        ),
        (["add", '{"first": 2, "second": 3}'], '{"result":5}\n'),
        (
            ["get_field", "--pretty", "--record", '{"k": [1]}', "--key=k"],
            '{\n  "result": [\n    1\n  ]\n}\n',
        ),
    ]
    for command, expected in cases:
        run = run_command(tools / command[0], *command[1:])

        assert run.returncode == 0, (command, run.stderr)
        assert run.stdout == expected, command


def test_script_stdin(tools: Path) -> None:
    """With no options, a tool reads JSON from stdin. Empty stdin is {} for ping."""
    add = run_command(tools / "add", stdin='{"first": 2, "second": 3}')
    ping = run_command(tools / "ping")

    assert add.stdout == '{"result":5}\n'
    assert ping.stdout == "pong"


def test_script_rejects_options(tools: Path) -> None:
    wrong_type = run_command(tools / "add", "--first=two", "--second", "3")
    missing = run_command(tools / "add", "--first", "2")

    assert wrong_type.returncode == 1
    assert "--first expects a JSON value of type integer" in wrong_type.stderr
    assert missing.returncode == 1
    assert json.loads(missing.stdout)["isError"] is True


def _invoke(
    fusefs: str, tool: Path, *args: str, stdin: str = ""
) -> subprocess.CompletedProcess[str]:
    return run_command(Path(fusefs), "invoke", str(tool), *args, stdin=stdin)
