"""Scripted OpenAI-compatible LLM server for end-to-end tests.

The server answers each chat completion with the next tool call in its script.
The position in the script is the number of assistant messages in the request,
so the answers depend only on the conversation and not on server state.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PROMPT_TOKENS = 120
COMPLETION_TOKENS = 30


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


class MockLLM:
    """Serves scripted tool calls on 127.0.0.1 until stop() is called."""

    def __init__(self, script: list[ToolCall]) -> None:
        self._script = script
        self._requests: list[dict[str, Any]] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    @property
    def requests(self) -> list[dict[str, Any]]:
        return list(self._requests)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _answer(self, request: dict[str, Any]) -> dict[str, Any]:
        self._requests.append(request)
        messages = request.get("messages", [])
        turn = sum(1 for message in messages if message.get("role") == "assistant")
        step = self._script[min(turn, len(self._script) - 1)]
        return _completion_body(turn, step, request.get("model", ""))

    def _handler_class(self) -> type[BaseHTTPRequestHandler]:
        answer = self._answer

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                if not self.path.endswith("/chat/completions"):
                    self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                self._send(HTTPStatus.OK, answer(request))

            def do_GET(self) -> None:
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def _send(self, status: HTTPStatus, body: dict[str, Any]) -> None:
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: Any) -> None:
                return

        return _Handler


def _completion_body(turn: int, step: ToolCall, model: str) -> dict[str, Any]:
    tool_call = {
        "id": f"call_{turn}",
        "type": "function",
        "function": {"name": step.name, "arguments": json.dumps(step.arguments)},
    }
    return {
        "id": f"chatcmpl-mock-{turn}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [tool_call],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {
            "prompt_tokens": PROMPT_TOKENS,
            "completion_tokens": COMPLETION_TOKENS,
            "total_tokens": PROMPT_TOKENS + COMPLETION_TOKENS,
        },
    }
