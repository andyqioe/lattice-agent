"""The collector sends the spans of agent work to Langfuse and drops the rest.

The test sends spans to the collector as OTLP/HTTP JSON, so it sets the
instrumentation scope of each span itself. The agent server of Agent Canvas
makes spans of each of these scopes.
"""

from __future__ import annotations

import secrets
import time
import uuid
from typing import Any, Final

import httpx
import pytest
from langfuse_api import COLLECTOR_URL, ENVIRONMENT, await_observations

pytestmark = pytest.mark.e2e

_SPAN_DURATION_NS: Final = 1_000_000


def test_collector_drops_spans_outside_agent_work(langfuse: httpx.Client) -> None:
    session_id = f"e2e-filter-{uuid.uuid4().hex[:8]}"
    turn = _make_span("conversation", session_id)
    # All spans go in one request, so Langfuse ingests them together.
    payload = _make_payload(
        {
            "lmnr.tracer": [turn],
            # An ACP agent streams one notification for each update of a turn.
            "acp.telemetry": [_make_span("acp.notification", session_id, turn)],
            # The UI polls the agent server, which traces each HTTP request.
            "fastapi": [_make_span("GET /server_info", session_id)],
        }
    )

    response = httpx.post(f"{COLLECTOR_URL}/v1/traces", json=payload, timeout=10)

    response.raise_for_status()
    observations = await_observations(langfuse, session_id, 1)
    assert [observation["name"] for observation in observations] == ["conversation"]
    assert observations[0]["environment"] == ENVIRONMENT


def _make_payload(spans_by_scope: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    service = {"key": "service.name", "value": {"stringValue": "agent-server"}}
    scope_spans = [
        {"scope": {"name": scope}, "spans": spans}
        for scope, spans in spans_by_scope.items()
    ]
    return {
        "resourceSpans": [
            {"resource": {"attributes": [service]}, "scopeSpans": scope_spans}
        ]
    }


def _make_span(
    name: str, session_id: str, parent: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Returns an OTLP span in the session; without a parent, in a new trace.

    Like each span of lattice-agent, the span names its Langfuse environment in
    the trace metadata.
    """
    start_ns = time.time_ns()
    attributes = {
        "session.id": session_id,
        "lmnr.association.properties.metadata.environment": ENVIRONMENT,
    }
    span = {
        "traceId": parent["traceId"] if parent else secrets.token_hex(16),
        "spanId": secrets.token_hex(8),
        "name": name,
        "kind": 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(start_ns + _SPAN_DURATION_NS),
        "attributes": [
            {"key": key, "value": {"stringValue": value}}
            for key, value in attributes.items()
        ],
    }
    if parent:
        span["parentSpanId"] = parent["spanId"]
    return span
