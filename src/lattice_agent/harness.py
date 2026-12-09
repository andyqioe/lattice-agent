"""Runs one task with the default OpenHands agent.

Importing this module imports openhands.sdk, which reads the tracing settings.
Call tracing.configure() before the import.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from openhands.sdk import LLM, Agent, AgentContext, Conversation
from openhands.sdk.conversation import get_agent_final_response
from openhands.sdk.conversation.state import ConversationExecutionStatus
from openhands.sdk.observability import observe
from openhands.tools.preset.default import get_default_agent
from pydantic import SecretStr

from lattice_agent import mcpfs, tracing

# The root span of every run. The collector types it as an agent in Langfuse.
_TRACE_NAME = "lattice-agent"


class HarnessError(RuntimeError):
    """The harness cannot start with the given settings."""


@dataclass(frozen=True)
class RunOutcome:
    conversation_id: str
    status: ConversationExecutionStatus
    answer: str

    @property
    def is_finished(self) -> bool:
        return self.status is ConversationExecutionStatus.FINISHED

    def to_json(self) -> str:
        return json.dumps(
            {
                "conversation_id": self.conversation_id,
                "status": self.status.value,
                "answer": self.answer,
            }
        )


def load_llm(env: Mapping[str, str]) -> LLM:
    """Builds the agent LLM from LLM_MODEL, LLM_API_KEY and LLM_BASE_URL."""
    model = env.get("LLM_MODEL")
    if not model:
        raise HarnessError("set LLM_MODEL to a LiteLLM model name")
    api_key = env.get("LLM_API_KEY")
    return LLM(
        model=model,
        api_key=SecretStr(api_key) if api_key else None,
        base_url=env.get("LLM_BASE_URL") or None,
        usage_id="agent",
    )


def run_task(
    task: str,
    workspace: Path,
    llm: LLM,
    user_id: str | None,
    metadata: Mapping[str, str],
    mcp_root: Path | None = None,
) -> RunOutcome:
    """Runs the agent on task until it finishes or stops.

    The run is one trace. Its root span has the task as input and the outcome as
    output, and the session id is the conversation id. Every span of the trace
    carries the metadata.

    Args:
        mcp_root: Where mcpfs mounts the MCP servers, if it does. The system
            prompt then tells the agent how to use the MCP tools in the mount.
    """
    conversation_id = uuid.uuid4()
    traced_run = observe(
        name=_TRACE_NAME,
        session_id=str(conversation_id),
        user_id=user_id,
        tags=[tracing.HARNESS_TAG],
        metadata=dict(metadata),
        # The trace input is the task, and the output is the RunOutcome.
        ignore_inputs=["workspace", "llm", "user_id", "conversation_id", "mcp_root"],
    )(_run_conversation)
    return traced_run(task, workspace, llm, user_id, conversation_id, mcp_root)


def _run_conversation(
    task: str,
    workspace: Path,
    llm: LLM,
    user_id: str | None,
    conversation_id: uuid.UUID,
    mcp_root: Path | None,
) -> RunOutcome:
    agent = _build_agent(llm, mcp_root)
    conversation = Conversation(
        agent=agent,
        workspace=str(workspace),
        conversation_id=conversation_id,
        user_id=user_id,
    )
    try:
        conversation.send_message(task)
        conversation.run()
        state = conversation.state
        return RunOutcome(
            conversation_id=str(conversation.id),
            status=state.execution_status,
            answer=get_agent_final_response(state.events),
        )
    finally:
        conversation.close()


def _build_agent(llm: LLM, mcp_root: Path | None) -> Agent:
    agent = get_default_agent(llm=llm, cli_mode=True)
    if mcp_root is None:
        return agent
    context = AgentContext(system_message_suffix=mcpfs.describe_mount(mcp_root))
    return agent.model_copy(update={"agent_context": context})
