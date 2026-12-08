"""Sends OpenHands SDK traces to the lattice observability collector.

The OpenHands SDK records OpenTelemetry spans through Laminar (lmnr) when an
OTLP endpoint is set in the environment. The SDK reads these settings once,
when openhands.sdk is first imported, so configure() must run before that
import. A process that starts the SDK in a child process, such as the chat
launcher, prepares the child environment with apply_settings() instead.
The collector in deploy/ maps the spans to Langfuse and holds the Langfuse
keys, so the agent process never sees them.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping, MutableMapping
from importlib.metadata import version
from typing import Final

# Every lattice-agent trace carries this tag, and its metadata names the harness
# version, so evals can compare harness versions.
HARNESS_TAG: Final = "lattice-agent"
# Langfuse files each trace under the environment that this variable names, and
# under "default" when it is unset. The Langfuse SDKs read the same variable.
ENVIRONMENT_KEY: Final = "LANGFUSE_TRACING_ENVIRONMENT"
# The environment names that Langfuse accepts. Langfuse keeps "langfuse" for
# its own environments.
_ENVIRONMENT_PATTERN: Final = re.compile(r"(?!langfuse)[a-z0-9_-]{1,40}")
_HARNESS_VERSION: Final = version("lattice-agent")

# The SDK turns tracing on when one of these is set. lmnr reads them in order.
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
    """Prepares env for the OpenHands SDK in this process and tells if tracing is on."""
    if _SDK_MODULE in sys.modules:
        raise TracingError("configure tracing before openhands.sdk is imported")
    return apply_settings(env)


def apply_settings(
    env: MutableMapping[str, str], default_endpoint: str | None = None
) -> bool:
    """Prepares env for a process that runs the OpenHands SDK.

    Args:
        env: The environment of the process that runs the SDK.
        default_endpoint: The OTLP endpoint to use when env sets none.

    Returns:
        Whether the SDK sends traces.
    """
    laminar_keys = [key for key in _LAMINAR_KEYS if env.get(key)]
    if laminar_keys:
        raise TracingError(
            f"unset {', '.join(laminar_keys)}: lattice-agent sends traces only "
            "to the OTLP endpoint of the lattice collector"
        )
    for key, value in _LOCAL_DEFAULTS.items():
        env.setdefault(key, value)
    if default_endpoint and read_endpoint(env) is None:
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = default_endpoint
    is_enabled = read_endpoint(env) is not None
    has_protocol = any(env.get(key) for key in _PROTOCOL_KEYS)
    if is_enabled and not has_protocol:
        env["OTEL_EXPORTER_OTLP_PROTOCOL"] = "http/protobuf"
    return is_enabled


def read_endpoint(env: Mapping[str, str]) -> str | None:
    """Returns the OTLP endpoint that the SDK sends traces to, or None."""
    return next((env[key] for key in _ENDPOINT_KEYS if env.get(key)), None)


def read_metadata(env: Mapping[str, str]) -> dict[str, str]:
    """Returns the metadata of every lattice-agent trace.

    The metadata names the harness version and, when env sets one, the Langfuse
    environment. The collector moves the environment out of the metadata to the
    Langfuse environment of each span.

    Raises:
        TracingError: Langfuse refuses the environment name that env sets.
    """
    metadata = {"harness_version": _HARNESS_VERSION}
    environment = env.get(ENVIRONMENT_KEY)
    if not environment:
        return metadata
    if not _ENVIRONMENT_PATTERN.fullmatch(environment):
        raise TracingError(
            f"{ENVIRONMENT_KEY}={environment!r} is not a Langfuse environment: "
            "use at most 40 lowercase letters, digits, - and _, "
            'and do not start with "langfuse"'
        )
    return metadata | {"environment": environment}


def flush() -> None:
    """Exports the spans that are still in the batch queue."""
    from lmnr import Laminar

    Laminar.flush()
