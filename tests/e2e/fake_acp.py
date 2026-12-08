"""A stand-in for Claude Code as an ACP agent, for the ACP chat e2e test.

The agent server starts this script as the ACP server of a chat. It speaks
newline-delimited JSON-RPC on stdin and stdout, like claude-agent-acp:

- It opens a shell call as "Terminal" with an empty input, and sends the
  command and the final title in a later update.
- It reports the cumulative cost of the session in a usage update, and names
  the model that answered in the _meta of that update.
- It reports the tokens of the turn in the prompt response. ACP counts the
  cached tokens apart from the input tokens.

Each prompt runs the same turn. The test reads the values below.
"""

from __future__ import annotations

import json
import sys
import uuid
from typing import Any, Final

REQUESTED_MODEL: Final = "opus"
ANSWERING_MODEL: Final = "claude-opus-4-7"
COMMAND: Final = "npm test"
COMMAND_OUTPUT: Final = "1 passing"
REPLY: Final = "The tests pass."
TURN_COST_USD: Final = 0.25
INPUT_TOKENS: Final = 100
OUTPUT_TOKENS: Final = 50
CACHE_READ_TOKENS: Final = 1000
CACHE_WRITE_TOKENS: Final = 200

_METHOD_NOT_FOUND: Final = -32601
_costs_usd: dict[str, float] = {}


def main() -> None:
    for line in sys.stdin:
        if line.strip():
            _answer(json.loads(line))


def _answer(message: dict[str, Any]) -> None:
    request_id = message.get("id")
    if request_id is None:
        return  # A notification, such as session/cancel, needs no response.
    params = message.get("params") or {}
    handlers = {
        "initialize": _initialize,
        "session/new": _open_session,
        # The SDK runs Claude Code in the mode that needs no permission prompts.
        "session/set_mode": _set_mode,
        "session/prompt": _run_turn,
    }
    handler = handlers.get(message["method"])
    if handler is None:
        error = {"code": _METHOD_NOT_FOUND, "message": message["method"]}
        _write({"jsonrpc": "2.0", "id": request_id, "error": error})
        return
    _write({"jsonrpc": "2.0", "id": request_id, "result": handler(params)})


def _initialize(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "protocolVersion": 1,
        "agentInfo": {"name": "fake-claude-agent-acp", "version": "1.0.0"},
        "agentCapabilities": {"loadSession": False},
        "authMethods": [],
    }


def _open_session(_params: dict[str, Any]) -> dict[str, Any]:
    model = {"value": REQUESTED_MODEL, "name": REQUESTED_MODEL.title()}
    option = {
        "id": "model",
        "name": "Model",
        "type": "select",
        "currentValue": REQUESTED_MODEL,
        "options": [model],
    }
    return {"sessionId": f"session-{uuid.uuid4().hex[:12]}", "configOptions": [option]}


def _set_mode(_params: dict[str, Any]) -> dict[str, Any]:
    return {}


def _run_turn(params: dict[str, Any]) -> dict[str, Any]:
    session_id = params["sessionId"]
    call_id = f"toolu_{uuid.uuid4().hex[:12]}"
    _notify(
        session_id,
        {
            "sessionUpdate": "tool_call",
            "toolCallId": call_id,
            "title": "Terminal",
            "kind": "execute",
            "status": "pending",
            "rawInput": {},
        },
    )
    _notify(
        session_id,
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call_id,
            "title": COMMAND,
            "rawInput": {"command": COMMAND},
        },
    )
    _notify(
        session_id,
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call_id,
            "status": "completed",
            "rawOutput": COMMAND_OUTPUT,
        },
    )
    text = {"type": "text", "text": REPLY}
    _notify(session_id, {"sessionUpdate": "agent_message_chunk", "content": text})
    _costs_usd[session_id] = _costs_usd.get(session_id, 0.0) + TURN_COST_USD
    _notify(
        session_id,
        {
            "sessionUpdate": "usage_update",
            "used": INPUT_TOKENS + CACHE_READ_TOKENS + CACHE_WRITE_TOKENS,
            "size": 200_000,
            "cost": {"amount": _costs_usd[session_id], "currency": "USD"},
            "_meta": {"_claude/model": ANSWERING_MODEL},
        },
    )
    usage = {
        "inputTokens": INPUT_TOKENS,
        "outputTokens": OUTPUT_TOKENS,
        "cachedReadTokens": CACHE_READ_TOKENS,
        "cachedWriteTokens": CACHE_WRITE_TOKENS,
        "totalTokens": (
            INPUT_TOKENS + OUTPUT_TOKENS + CACHE_READ_TOKENS + CACHE_WRITE_TOKENS
        ),
    }
    return {"stopReason": "end_turn", "usage": usage}


def _notify(session_id: str, update: dict[str, Any]) -> None:
    params = {"sessionId": session_id, "update": update}
    _write({"jsonrpc": "2.0", "method": "session/update", "params": params})


def _write(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
