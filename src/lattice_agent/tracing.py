"""Sends OpenHands SDK traces to the lattice observability collector.

The OpenHands SDK records OpenTelemetry spans through Laminar (lmnr) when an
OTLP endpoint is set in the environment. The SDK reads these settings once,
when openhands.sdk is first imported, so configure() must run before that
import. The collector in deploy/ maps the spans to Langfuse and holds the
Langfuse keys, so the agent process never sees them.
"""

from __future__ import annotations

import sys
from collections.abc import MutableMapping

# The SDK turns tracing on when one of these is set.
_ENDPOINT_KEYS = (
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_ENDPOINT",
)
# lmnr uses gRPC unless one of these selects HTTP. The collector accepts HTTP.
_PROTOCOL_KEYS = (
    "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL",
    "OTEL_EXPORTER_OTLP_PROTOCOL",
    "OTEL_PROTOCOL",
    "OTEL_EXPORTER",
)
# With these, lmnr sends the traces to a Laminar server instead of the collector.
_LAMINAR_KEYS = ("LMNR_PROJECT_API_KEY", "LMNR_BASE_URL")
_SDK_MODULE = "openhands.sdk"

# Settings that keep the process from contacting hosts other than the LLM.
_LOCAL_DEFAULTS = {
    # LiteLLM downloads its model price table from GitHub on import.
    "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    "OPENHANDS_SUPPRESS_BANNER": "1",
}


class TracingError(RuntimeError):
    """The environment would send traces somewhere other than the collector."""


def configure(env: MutableMapping[str, str]) -> bool:
    """Prepares env for the OpenHands SDK and tells if tracing is on."""
    if _SDK_MODULE in sys.modules:
        raise TracingError("configure tracing before openhands.sdk is imported")
    laminar_keys = [key for key in _LAMINAR_KEYS if env.get(key)]
    if laminar_keys:
        raise TracingError(
            f"unset {', '.join(laminar_keys)}: lattice-agent sends traces only "
            "to the OTLP endpoint of the lattice collector"
        )
    for key, value in _LOCAL_DEFAULTS.items():
        env.setdefault(key, value)
    is_enabled = any(env.get(key) for key in _ENDPOINT_KEYS)
    has_protocol = any(env.get(key) for key in _PROTOCOL_KEYS)
    if is_enabled and not has_protocol:
        env["OTEL_EXPORTER_OTLP_PROTOCOL"] = "http/protobuf"
    return is_enabled


def flush() -> None:
    """Exports the spans that are still in the batch queue."""
    from lmnr import Laminar

    Laminar.flush()
