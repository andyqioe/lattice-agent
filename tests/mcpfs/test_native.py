"""lattice-agent run --mcp-mode native connects the agent to the MCP servers as
an MCP client.

OpenHands starts the servers, lists their tools in every LLM request, and stops
the servers after the run. With more than one server, each tool name starts
with its server name. These tests need no FUSE.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from cli_runs import FINISH, StartLLM, run_cli, write_config
from mock_llm import COMPLETION_TOKENS, PROMPT_TOKENS, ToolCall
from probes import find_processes

from lattice_agent.mcp_config import StdioServer

_EXIT_STOPPED: Final = 1


def test_run_native(
    make_dummy: Callable[..., StdioServer], start_llm: StartLLM, tmp_path: Path
) -> None:
    """The agent calls a tool of one of two servers, and the outcome has the usage."""
    name = f"native-{uuid.uuid4().hex[:8]}"
    get_info = ToolCall("beta_get_info", {})
    llm = start_llm([get_info, FINISH])
    servers = {"alpha": make_dummy(f"{name}-alpha"), "beta": make_dummy(f"{name}-beta")}
    config = write_config(tmp_path, servers)

    run = run_cli(llm, tmp_path, "--mcp-config", config, "--mcp-mode", "native")

    assert run.returncode == 0, run.stderr[-4000:]
    outcome = json.loads(run.stdout)
    assert outcome["status"] == "finished"
    assert outcome["commands"] == []
    assert outcome["usage"]["llm_calls"] == 2
    assert outcome["usage"]["input_tokens"] == 2 * PROMPT_TOKENS
    assert outcome["usage"]["output_tokens"] == 2 * COMPLETION_TOKENS
    tool_names = {tool["function"]["name"] for tool in llm.requests[0]["tools"]}
    assert {"alpha_add", "beta_add", "beta_get_info"} <= tool_names
    assert f"{name}-beta" in _read_tool_result(llm.requests[1])
    system_prompt = json.dumps(llm.requests[0]["messages"][0])
    assert "MCP servers are mounted" not in system_prompt
    assert not find_processes(name)


def test_run_native_step_limit(
    make_dummy: Callable[..., StdioServer], start_llm: StartLLM, tmp_path: Path
) -> None:
    """At --max-steps, the run stops with the status error."""
    add = ToolCall("add", {"first": 2, "second": 3})
    llm = start_llm([add, add, FINISH])
    config = write_config(tmp_path, {"dummy": make_dummy()})

    run = run_cli(
        llm,
        tmp_path,
        *["--mcp-config", config, "--mcp-mode", "native", "--max-steps", "1"],
    )

    assert run.returncode == _EXIT_STOPPED, run.stderr[-4000:]
    outcome = json.loads(run.stdout)
    assert outcome["status"] == "error"
    assert outcome["usage"]["llm_calls"] == 1
    assert len(llm.requests) == 1


def _read_tool_result(request: dict[str, Any]) -> str:
    """Returns the text of the last tool result in an LLM request."""
    results = [message for message in request["messages"] if message["role"] == "tool"]
    return json.dumps(results[-1]["content"])
