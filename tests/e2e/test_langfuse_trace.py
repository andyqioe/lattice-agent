"""An agent run through the lattice-agent CLI becomes one Langfuse trace.

The test drives the real CLI against a scripted LLM, and it reads the result
from the Langfuse public API, so it covers the whole path:
OpenHands SDK -> OTel collector -> Langfuse.
Start the stack first: deploy/init-env.sh, then docker compose -f
deploy/compose.yaml up -d.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from collections import Counter
from importlib.metadata import version
from pathlib import Path

import httpx
import pytest
from langfuse_api import (
    COLLECTOR_URL,
    ENVIRONMENT,
    MODEL,
    await_observations,
    find_laminar_keys,
    select_named,
    select_one,
    select_typed,
)
from mock_llm import COMPLETION_TOKENS, PROMPT_TOKENS, MockLLM, ToolCall

from lattice_agent import tracing

pytestmark = pytest.mark.e2e

# lattice-agent, conversation, send_message, run, 2 x agent.step,
# 2 x LLM call, 2 x tool call
OBSERVATION_COUNT = 10
ANSWER = "printed the marker"


MARKER = f"lattice-e2e-{uuid.uuid4().hex[:8]}"
SCRIPT = [
    ToolCall("terminal", {"command": f"echo {MARKER}", "summary": "print marker"}),
    ToolCall("finish", {"message": ANSWER}),
]


@pytest.mark.parametrize("mock_llm", [SCRIPT], indirect=True)
def test_agent_run_becomes_one_trace(
    langfuse: httpx.Client, mock_llm: MockLLM, tmp_path: Path
) -> None:
    user_id = f"e2e-user-{uuid.uuid4().hex[:8]}"
    task = f"Print {MARKER} in the terminal."

    run = _run_cli(task, tmp_path, user_id, mock_llm.base_url)

    assert run.returncode == 0, run.stderr[-4000:]
    summary = json.loads(run.stdout)
    assert summary["status"] == "finished"
    assert summary["answer"] == ANSWER
    observations = await_observations(
        langfuse, summary["conversation_id"], OBSERVATION_COUNT
    )

    by_type = Counter(observation["type"] for observation in observations)
    assert by_type == {"AGENT": 2, "SPAN": 4, "GENERATION": 2, "TOOL": 2}
    assert len({observation["traceId"] for observation in observations}) == 1
    for observation in observations:
        assert observation["sessionId"] == summary["conversation_id"]
        assert observation["userId"] == user_id
        assert observation["environment"] == ENVIRONMENT
        assert not find_laminar_keys(observation)

    root = select_one(observations, name="lattice-agent")
    assert root["type"] == "AGENT"
    assert root["parentObservationId"] is None
    assert root["tags"] == ["lattice-agent"]
    assert root["metadata"]["harness_version"] == version("lattice-agent")
    assert root["metadata"]["resourceAttributes.service.name"] == "lattice-agent"
    assert json.loads(root["input"]) == {"task": task}
    assert json.loads(root["output"]) == summary

    conversation = select_one(observations, name="conversation")
    assert conversation["type"] == "AGENT"
    assert conversation["parentObservationId"] == root["id"]

    message = select_one(observations, name="conversation.send_message")
    assert task in message["input"]

    for step in select_named(observations, "agent.step"):
        assert step["input"] is None

    generations = select_typed(observations, "GENERATION")
    for generation in generations:
        assert generation["model"] == MODEL
        assert generation["usageDetails"]["input"] == PROMPT_TOKENS
        assert generation["usageDetails"]["output"] == COMPLETION_TOKENS
        assert generation["totalCost"] > 0
        assert task in generation["input"]
    assert f"echo {MARKER}" in generations[0]["output"]

    terminal = select_one(observations, name="TerminalAction")
    assert terminal["type"] == "TOOL"
    assert f"echo {MARKER}" in terminal["input"]
    assert MARKER in terminal["output"]
    assert terminal["metadata"]["tool_call_id"] == "call_0"
    finish = select_one(observations, name="FinishAction")
    assert ANSWER in finish["output"]


def _run_cli(
    task: str, workspace: Path, user_id: str, llm_url: str
) -> subprocess.CompletedProcess[str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("OTEL_", "LMNR_", "LLM_"))
    }
    env |= {
        "LLM_MODEL": MODEL,
        "LLM_API_KEY": "unused",
        "LLM_BASE_URL": llm_url,
        "OTEL_EXPORTER_OTLP_ENDPOINT": COLLECTOR_URL,
        tracing.ENVIRONMENT_KEY: ENVIRONMENT,
    }
    command = [
        str(Path(sys.executable).parent / "lattice-agent"),
        "run",
        task,
        "--workspace",
        str(workspace),
        "--user-id",
        user_id,
    ]
    return subprocess.run(
        command, env=env, capture_output=True, text=True, timeout=300, check=False
    )
