"""Runs one task with the default OpenHands agent.

Importing this module imports openhands.sdk, which reads the tracing settings.
Call tracing.configure() before the import.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, assert_never

from openhands.sdk import LLM, Agent, AgentContext, Conversation
from openhands.sdk.conversation import get_agent_final_response
from openhands.sdk.conversation.state import ConversationExecutionStatus
from openhands.sdk.event import ActionEvent, Event, ObservationEvent
from openhands.sdk.llm.utils.metrics import Metrics
from openhands.sdk.mcp import MCPServer
from openhands.sdk.observability import observe
from openhands.tools.preset.default import get_default_agent
from openhands.tools.terminal import TerminalAction, TerminalObservation
from pydantic import SecretStr

from lattice_agent import mcpfs, tracing
from lattice_agent.mcp_config import HttpServer, Server, StdioServer

# The root span of every run. The collector types it as an agent in Langfuse.
_TRACE_NAME: Final = "lattice-agent"


class HarnessError(RuntimeError):
    """The harness cannot start with the given settings."""


@dataclass(frozen=True)
class MountedTools:
    """MCP servers that mcpfs has mounted as files at root.

    The system prompt tells the agent how to find and run the tools with its
    terminal, and which search to use.
    """

    root: Path
    search: mcpfs.SearchMode = mcpfs.SearchMode.LITERAL


@dataclass(frozen=True)
class NativeTools:
    """MCP servers that the agent connects to as an MCP client.

    Every LLM request lists all the tools of the servers. With more than one
    server, OpenHands names each tool SERVER_TOOL.
    """

    servers: Mapping[str, Server]


type McpTools = MountedTools | NativeTools


@dataclass(frozen=True)
class Usage:
    """What the LLM calls of one run used."""

    llm_calls: int
    # All prompt tokens, also the tokens read from or written to the cache.
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class Command:
    """A terminal command of the agent, and the output that the agent saw."""

    line: str
    # Empty when the run stopped before the command gave its output.
    output: str


@dataclass(frozen=True)
class RunOutcome:
    conversation_id: str
    status: ConversationExecutionStatus
    answer: str
    usage: Usage
    # The terminal commands of the agent, in order.
    commands: tuple[Command, ...]

    @property
    def is_finished(self) -> bool:
        return self.status is ConversationExecutionStatus.FINISHED

    def to_json(self) -> str:
        return json.dumps(
            {
                "conversation_id": self.conversation_id,
                "status": self.status.value,
                "answer": self.answer,
                "usage": asdict(self.usage),
                "commands": [asdict(command) for command in self.commands],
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
    tools: McpTools | None,
    max_steps: int,
) -> RunOutcome:
    """Runs the agent on task until it finishes, stops, or takes max_steps steps.

    The run is one trace. Its root span has the task as input and the outcome as
    output, and the session id is the conversation id. Every span of the trace
    carries the metadata.

    Args:
        tools: The MCP servers of the run, mounted by mcpfs or connected
            natively, if the run has any.
        max_steps: The most LLM calls of the agent. At the limit, the run stops
            with the status ERROR.
    """
    conversation_id = uuid.uuid4()
    traced_run = observe(
        name=_TRACE_NAME,
        session_id=str(conversation_id),
        user_id=user_id,
        tags=[tracing.HARNESS_TAG],
        metadata=dict(metadata),
        # The trace input is the task, and the output is the RunOutcome.
        ignore_inputs=[
            "workspace",
            "llm",
            "user_id",
            "conversation_id",
            "tools",
            "max_steps",
        ],
    )(_run_conversation)
    return traced_run(task, workspace, llm, user_id, conversation_id, tools, max_steps)


def _run_conversation(
    task: str,
    workspace: Path,
    llm: LLM,
    user_id: str | None,
    conversation_id: uuid.UUID,
    tools: McpTools | None,
    max_steps: int,
) -> RunOutcome:
    agent = _build_agent(llm, tools)
    conversation = Conversation(
        agent=agent,
        workspace=str(workspace),
        conversation_id=conversation_id,
        user_id=user_id,
        max_iteration_per_run=max_steps,
    )
    try:
        conversation.send_message(task)
        conversation.run()
        state = conversation.state
        return RunOutcome(
            conversation_id=str(conversation.id),
            status=state.execution_status,
            answer=get_agent_final_response(state.events),
            usage=_read_usage(conversation.conversation_stats.get_combined_metrics()),
            commands=_list_commands(state.events),
        )
    finally:
        conversation.close()


def _build_agent(llm: LLM, tools: McpTools | None) -> Agent:
    agent = get_default_agent(llm=llm, cli_mode=True)
    match tools:
        case None:
            return agent
        case MountedTools(root=root, search=search):
            hint = mcpfs.describe_mount(root, search)
            context = AgentContext(system_message_suffix=hint)
            return agent.model_copy(update={"agent_context": context})
        case NativeTools(servers=servers):
            config = {name: _to_openhands(server) for name, server in servers.items()}
            return agent.model_copy(update={"mcp_config": config})
        case _:
            assert_never(tools)


def _to_openhands(server: Server) -> MCPServer:
    match server:
        case HttpServer():
            return MCPServer(url=server.url, timeout=server.timeout_s)
        case StdioServer():
            return MCPServer(
                command=server.command,
                args=list(server.args),
                timeout=server.timeout_s,
            )


def _read_usage(metrics: Metrics) -> Usage:
    tokens = metrics.accumulated_token_usage
    return Usage(
        llm_calls=len(metrics.token_usages),
        input_tokens=tokens.prompt_tokens if tokens else 0,
        cache_read_tokens=tokens.cache_read_tokens if tokens else 0,
        cache_write_tokens=tokens.cache_write_tokens if tokens else 0,
        output_tokens=tokens.completion_tokens if tokens else 0,
        cost_usd=metrics.accumulated_cost,
    )


def _list_commands(events: Sequence[Event]) -> tuple[Command, ...]:
    outputs = {
        event.action_id: event.observation.text
        for event in events
        if isinstance(event, ObservationEvent)
        and isinstance(event.observation, TerminalObservation)
    }
    return tuple(
        Command(event.action.command, outputs.get(event.id, ""))
        for event in events
        if isinstance(event, ActionEvent) and isinstance(event.action, TerminalAction)
    )
