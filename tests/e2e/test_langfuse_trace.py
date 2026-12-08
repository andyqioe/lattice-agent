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
import time
import uuid
from collections import Counter
from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx
import pytest
from mock_llm import COMPLETION_TOKENS, PROMPT_TOKENS, MockLLM, ToolCall

pytestmark = pytest.mark.e2e

REPO_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_DIR / "deploy" / ".env"
COLLECTOR_URL = "http://127.0.0.1:4318"
COLLECTOR_HEALTH_URL = "http://127.0.0.1:13133/"
LANGFUSE_URL = "http://127.0.0.1:3000"
# LiteLLM has a price for this model, so the run also records a cost.
MODEL = "openai/gpt-4o-mini"
INGEST_TIMEOUT_S = 90
# lattice-agent, conversation, send_message, run, 2 x agent.step,
# 2 x LLM call, 2 x tool call
OBSERVATION_COUNT = 10
ANSWER = "printed the marker"


@pytest.fixture(scope="module")
def langfuse() -> Iterator[httpx.Client]:
    keys = _read_env_file(ENV_FILE)
    _require_healthy(COLLECTOR_HEALTH_URL)
    _require_healthy(f"{LANGFUSE_URL}/api/public/health")
    auth = (
        keys["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"],
        keys["LANGFUSE_INIT_PROJECT_SECRET_KEY"],
    )
    with httpx.Client(base_url=LANGFUSE_URL, auth=auth, timeout=10) as client:
        yield client


@pytest.fixture
def mock_llm(request: pytest.FixtureRequest) -> Iterator[MockLLM]:
    server = MockLLM(request.param)
    server.start()
    yield server
    server.stop()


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
    observations = _wait_for_observations(langfuse, summary["conversation_id"])

    by_type = Counter(observation["type"] for observation in observations)
    assert by_type == {"AGENT": 2, "SPAN": 4, "GENERATION": 2, "TOOL": 2}
    assert len({observation["traceId"] for observation in observations}) == 1
    for observation in observations:
        assert observation["sessionId"] == summary["conversation_id"]
        assert observation["userId"] == user_id
        assert not _laminar_keys(observation)

    root = _only(observations, name="lattice-agent")
    assert root["type"] == "AGENT"
    assert root["parentObservationId"] is None
    assert root["tags"] == ["lattice-agent"]
    assert root["metadata"]["harness_version"] == version("lattice-agent")
    assert root["metadata"]["resourceAttributes.service.name"] == "lattice-agent"
    assert json.loads(root["input"]) == {"task": task}
    assert json.loads(root["output"]) == summary

    conversation = _only(observations, name="conversation")
    assert conversation["type"] == "AGENT"
    assert conversation["parentObservationId"] == root["id"]

    message = _only(observations, name="conversation.send_message")
    assert task in message["input"]

    for step in _named(observations, "agent.step"):
        assert step["input"] is None

    generations = _typed(observations, "GENERATION")
    for generation in generations:
        assert generation["model"] == MODEL
        assert generation["usageDetails"]["input"] == PROMPT_TOKENS
        assert generation["usageDetails"]["output"] == COMPLETION_TOKENS
        assert generation["totalCost"] > 0
        assert task in generation["input"]
    assert f"echo {MARKER}" in generations[0]["output"]

    terminal = _only(observations, name="TerminalAction")
    assert terminal["type"] == "TOOL"
    assert f"echo {MARKER}" in terminal["input"]
    assert MARKER in terminal["output"]
    assert terminal["metadata"]["tool_call_id"] == "call_0"
    finish = _only(observations, name="FinishAction")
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


def _wait_for_observations(
    langfuse: httpx.Client, session_id: str
) -> list[dict[str, Any]]:
    """Polls until Langfuse has ingested every observation of the session."""
    deadline = time.monotonic() + INGEST_TIMEOUT_S
    observations: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        observations = _fetch_observations(langfuse, session_id)
        if len(observations) >= OBSERVATION_COUNT:
            return observations
        time.sleep(2)
    names = sorted(observation["name"] for observation in observations)
    pytest.fail(f"Langfuse has {len(observations)} observations: {names}")


def _fetch_observations(
    langfuse: httpx.Client, session_id: str
) -> list[dict[str, Any]]:
    response = langfuse.get(
        "/api/public/v2/observations",
        params={
            "sessionId": session_id,
            "fields": "core,basic,io,metadata,model,usage,trace_context",
            "limit": 100,
        },
    )
    response.raise_for_status()
    return response.json()["data"]


def _named(observations: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [observation for observation in observations if observation["name"] == name]


def _typed(observations: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    matches = [obs for obs in observations if obs["type"] == kind]
    return sorted(matches, key=lambda observation: observation["startTime"])


def _only(observations: list[dict[str, Any]], name: str) -> dict[str, Any]:
    matches = _named(observations, name)
    assert len(matches) == 1, f"expected one {name}, found {len(matches)}"
    return matches[0]


def _laminar_keys(observation: dict[str, Any]) -> list[str]:
    metadata = observation.get("metadata") or {}
    return [key for key in metadata if "lmnr." in key]


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        pytest.fail(f"{path} is missing. Run deploy/init-env.sh first.")
    lines = path.read_text().splitlines()
    settings = (line.split("=", 1) for line in lines if "=" in line)
    return {key: value for key, value in settings if not key.startswith("#")}


def _require_healthy(url: str) -> None:
    try:
        httpx.get(url, timeout=5).raise_for_status()
    except httpx.HTTPError as error:
        pytest.fail(
            f"{url} is not healthy ({error}). "
            "Start the stack: docker compose -f deploy/compose.yaml up -d"
        )
