"""The runner of the retrieval eval runs episodes with a scripted LLM.

The scripted agent calls sam_build in each arm, and the call log of the mock
servers shows the call. The mcpfs arms skip where FUSE is missing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Final

import pytest
from cli_runs import FINISH, StartLLM, make_env
from mock_llm import MockLLM, ToolCall

from evals.retrieval.mock_server import REPLY
from evals.retrieval.queries import QUERIES_PATH, load_requests
from evals.retrieval.run import (
    TASK_LINE,
    Arm,
    End,
    Episode,
    Settings,
    load_results,
    main,
    read_settings,
    run_episode,
)

_REQUEST: Final = next(r for r in load_requests() if r.id == "verbatim-sam")
# In a mount, the workspace and the mount are next to each other.
_MOUNTED_CALL: Final = ToolCall(
    "terminal", {"command": "../mcp/tools/sam_build", "summary": "build"}
)
# With more than one server, OpenHands names each tool SERVER_TOOL.
_NATIVE_CALL: Final = ToolCall("serverless_sam_build", {})
_TIMEOUT_S: Final = 120.0


def _settings(llm: MockLLM, **env: str) -> tuple[Settings, dict[str, str]]:
    environment = make_env(llm, **env)
    settings = read_settings(environment, 5, _TIMEOUT_S, QUERIES_PATH)
    return settings, environment


def test_native_episode(start_llm: StartLLM) -> None:
    llm = start_llm([_NATIVE_CALL, FINISH])
    settings, env = _settings(llm)

    result = run_episode(Episode(_REQUEST, Arm.NATIVE, 0), settings, env)

    assert result.end is End.FINISHED, result.stderr_tail
    assert [(call.server, call.tool) for call in result.calls] == [
        ("serverless", "sam_build")
    ]
    assert result.outcome is not None
    assert result.outcome.usage.llm_calls == 2
    tool_names = {tool["function"]["name"] for tool in llm.requests[0]["tools"]}
    assert {"serverless_sam_build", "workspace_manage_calendar"} <= tool_names
    task = json.dumps(llm.requests[0]["messages"][-1])
    assert json.dumps(f"{_REQUEST.query}\n\n{TASK_LINE}")[1:-1] in task


@pytest.mark.parametrize("arm", [Arm.LITERAL, Arm.SEMANTIC])
def test_mounted_episode(fusefs: str, start_llm: StartLLM, arm: Arm) -> None:
    llm = start_llm([_MOUNTED_CALL, FINISH])
    settings, env = _settings(llm, MCPFS_SEMANTIC_MODEL="unused")

    result = run_episode(Episode(_REQUEST, arm, 0), settings, env)

    assert result.end is End.FINISHED, result.stderr_tail
    assert [call.tool for call in result.calls] == ["sam_build"]
    assert result.outcome is not None
    [command] = result.outcome.commands
    assert REPLY.format(tool="sam_build") in command.output
    tool_names = {tool["function"]["name"] for tool in llm.requests[0]["tools"]}
    assert "serverless_sam_build" not in tool_names
    system_prompt = json.dumps(llm.requests[0]["messages"][0])
    search = "search --semantic --tools" if arm is Arm.SEMANTIC else "search --tools"
    assert search in system_prompt


def test_episode_timeout(start_llm: StartLLM) -> None:
    """At the time limit, the runner stops lattice-agent, and keeps the calls."""
    sleep = ToolCall("terminal", {"command": "sleep 120", "summary": "wait"})
    llm = start_llm([_NATIVE_CALL, sleep, FINISH])
    settings, env = _settings(llm)
    short = settings.model_copy(update={"timeout_s": 40.0})

    result = run_episode(Episode(_REQUEST, Arm.NATIVE, 0), short, env)

    assert result.end is End.TIMEOUT
    assert result.exit_code is None
    assert result.outcome is None
    assert [call.tool for call in result.calls] == ["sam_build"]
    assert result.wall_s < 40.0 + 35.0


def test_episode_crash(start_llm: StartLLM) -> None:
    """lattice-agent refuses the settings, so the episode has no outcome."""
    llm = start_llm([FINISH])
    settings, env = _settings(llm)
    broken = settings.model_copy(update={"max_steps": 0})

    result = run_episode(Episode(_REQUEST, Arm.NATIVE, 0), broken, env)

    assert result.end is End.CRASHED
    assert result.exit_code == 2
    assert "--max-steps" in result.stderr_tail


def test_main_resumes(
    start_llm: StartLLM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second run with the same results file runs no episode again."""
    llm = start_llm([_NATIVE_CALL, FINISH])
    env = make_env(llm)
    for key in list(os.environ):
        monkeypatch.delenv(key)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    results = tmp_path / "results.jsonl"
    args = ["--results", str(results), "--arms", "native", "--sample", "2"]

    assert main(args) == 0
    assert main(args) == 0

    saved = load_results(results)
    assert len(saved) == 2
    assert {result.end for result in saved} == {End.FINISHED}
    assert len(llm.requests) == 4
