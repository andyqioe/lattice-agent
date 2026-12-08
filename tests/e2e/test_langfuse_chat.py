"""Each turn of a chat in Agent Canvas becomes one Langfuse trace.

Agent Canvas runs each chat in an OpenHands agent server. The test starts that
agent server with the environment that lattice-agent canvas gives Agent Canvas.
It sends two messages through the agent server API, as the Agent Canvas UI
does, and it reads the result from the Langfuse public API.
Start the stack first: deploy/init-env.sh, then docker compose -f
deploy/compose.yaml up -d.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from langfuse_api import (
    MODEL,
    await_observations,
    fetch_since,
    find_laminar_keys,
    read_scope,
    select_named,
    select_one,
    select_typed,
)
from mock_llm import MockLLM, ToolCall
from openhands.sdk.conversation.state import ConversationExecutionStatus

from lattice_agent import canvas

pytestmark = pytest.mark.e2e

AGENT_SERVER: Final = Path(sys.executable).parent / "agent-server"
USER_ID: Final = f"e2e-user-{uuid.uuid4().hex[:8]}"
TENANT: Final = "e2e-tenant"
FIRST_MESSAGE: Final = "Hello, this is the first message."
SECOND_MESSAGE: Final = "And this is the second message."
FIRST_REPLY: Final = "This is the first reply."
SECOND_REPLY: Final = "This is the second reply."
SCRIPT: Final = [
    ToolCall("finish", {"message": FIRST_REPLY}),
    ToolCall("finish", {"message": SECOND_REPLY}),
]
# Turn 1: conversation, send_message, generate_title with its LLM call, arun,
# agent.astep with its LLM call, and the finish call.
# Turn 2: the same, without the title.
OBSERVATION_COUNT: Final = 14
STARTUP_TIMEOUT_S: Final = 120
TURN_TIMEOUT_S: Final = 60


@dataclass(frozen=True)
class AgentServer:
    client: httpx.Client
    log_path: Path
    started_at: str


@pytest.fixture
def agent_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[AgentServer]:
    """Runs the agent server with the environment of lattice-agent canvas."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    session_key = uuid.uuid4().hex
    settings = canvas.CanvasSettings(user_id=USER_ID, tenant=TENANT, port=0)
    env = canvas.build_env({"PATH": os.environ["PATH"], "HOME": str(home)}, settings)
    # Agent Canvas gives its agent server these settings.
    env |= {
        "OH_SESSION_API_KEYS_0": session_key,
        "OH_PERSISTENCE_DIR": str(tmp_path / "state"),
        "OH_CONVERSATIONS_PATH": str(tmp_path / "conversations"),
        "OH_BASH_EVENTS_DIR": str(tmp_path / "bash_events"),
        "OH_ENABLE_VSCODE": "false",
    }
    port = _find_port()
    log_path = tmp_path / "agent-server.log"
    started_at = datetime.now(UTC).isoformat()
    command = [str(AGENT_SERVER), "--host", "127.0.0.1", "--port", str(port)]
    with log_path.open("w") as log:
        server = subprocess.Popen(
            command, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=tmp_path
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={"X-Session-API-Key": session_key},
                timeout=30,
            ) as client:
                _await_ready(client, server, log_path)
                yield AgentServer(
                    client=client, log_path=log_path, started_at=started_at
                )
        finally:
            server.terminate()
            server.wait(timeout=30)


@pytest.mark.parametrize("mock_llm", [SCRIPT], indirect=True)
def test_each_chat_turn_becomes_one_trace(
    langfuse: httpx.Client,
    mock_llm: MockLLM,
    agent_server: AgentServer,
    tmp_path: Path,
) -> None:
    client = agent_server.client
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    conversation_id = _start_chat(client, FIRST_MESSAGE, workspace, mock_llm.base_url)
    _await_turns(client, conversation_id, 1)
    _send_message(client, conversation_id, SECOND_MESSAGE)
    _await_turns(client, conversation_id, 2)

    observations = await_observations(langfuse, conversation_id, OBSERVATION_COUNT)
    assert len(observations) == OBSERVATION_COUNT
    for observation in observations:
        assert observation["sessionId"] == conversation_id
        assert observation["userId"] == USER_ID
        assert not find_laminar_keys(observation)

    first, second = select_named(observations, "conversation")
    turns = [
        (first, FIRST_MESSAGE, FIRST_REPLY),
        (second, SECOND_MESSAGE, SECOND_REPLY),
    ]
    for root, message, reply in turns:
        assert root["type"] == "AGENT"
        assert root["parentObservationId"] is None
        assert json.loads(root["input"]) == message
        assert json.loads(root["output"]) == reply
        assert sorted(root["tags"]) == ["chat", "lattice-agent"]
        assert root["metadata"]["tenant"] == TENANT
        assert root["metadata"]["harness_version"] == version("lattice-agent")
    trace_ids = {observation["traceId"] for observation in observations}
    assert trace_ids == {first["traceId"], second["traceId"]}
    assert first["traceId"] != second["traceId"]

    # Agent Canvas names the chat with an LLM call while the first turn runs.
    title = select_one(observations, "conversation.generate_title")
    assert title["traceId"] == first["traceId"]

    for step in select_named(observations, "agent.astep"):
        assert step["input"] is None

    # One LLM call for the title, and one in each turn.
    generations = select_typed(observations, "GENERATION")
    assert len(generations) == 3
    for generation in generations:
        assert generation["model"] == MODEL
        assert generation["totalCost"] > 0
        assert generation["output"]

    assert "Failed to detach context" not in agent_server.log_path.read_text()

    # The agent server also traces each HTTP request, and the collector drops
    # these spans. The spans of a request end before the turns that follow it.
    window = fetch_since(langfuse, agent_server.started_at)
    assert not [obs["name"] for obs in window if read_scope(obs) == "fastapi"]


def _start_chat(
    client: httpx.Client, message: str, workspace: Path, llm_url: str
) -> str:
    """Starts a chat as Agent Canvas does, with a streaming LLM."""
    llm = {
        "model": MODEL,
        "base_url": llm_url,
        "api_key": "unused",
        "stream": True,
        "usage_id": "agent",
    }
    response = client.post(
        "/api/conversations",
        json={
            "agent_settings": {"llm": llm},
            "workspace": {"working_dir": str(workspace)},
            "initial_message": {**_user_message(message), "run": True},
        },
    )
    response.raise_for_status()
    return response.json()["id"]


def _send_message(client: httpx.Client, conversation_id: str, message: str) -> None:
    response = client.post(
        f"/api/conversations/{conversation_id}/events",
        json={**_user_message(message), "run": True},
    )
    response.raise_for_status()


def _user_message(text: str) -> dict[str, Any]:
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def _await_turns(client: httpx.Client, conversation_id: str, count: int) -> None:
    """Polls until the agent has answered `count` messages and stopped."""
    deadline = time.monotonic() + TURN_TIMEOUT_S
    status = ConversationExecutionStatus.IDLE
    while time.monotonic() < deadline:
        status = _read_status(client, conversation_id)
        is_answered = _count_answers(client, conversation_id) >= count
        if is_answered and status.is_terminal():
            assert status is ConversationExecutionStatus.FINISHED
            return
        time.sleep(0.5)
    pytest.fail(f"turn {count} did not finish; the chat is {status.value}")


def _read_status(
    client: httpx.Client, conversation_id: str
) -> ConversationExecutionStatus:
    response = client.get(f"/api/conversations/{conversation_id}")
    response.raise_for_status()
    return ConversationExecutionStatus(response.json()["execution_status"])


def _count_answers(client: httpx.Client, conversation_id: str) -> int:
    """Counts the results of the finish calls, one in each turn of the script."""
    response = client.get(
        f"/api/conversations/{conversation_id}/events/count",
        params={"kind": "ObservationEvent"},
    )
    response.raise_for_status()
    return response.json()


def _await_ready(
    client: httpx.Client, server: subprocess.Popen[bytes], log_path: Path
) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        if server.poll() is not None:
            pytest.fail(f"the agent server stopped:\n{log_path.read_text()[-4000:]}")
        if _is_ready(client):
            return
        time.sleep(0.5)
    pytest.fail(f"the agent server is not ready:\n{log_path.read_text()[-4000:]}")


def _is_ready(client: httpx.Client) -> bool:
    try:
        return client.get("/ready").status_code == httpx.codes.OK
    except httpx.TransportError:
        return False


def _find_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
