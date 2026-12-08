"""The tracing settings send OpenHands SDK spans only to the lattice collector."""

from __future__ import annotations

import sys
from importlib.metadata import version

import pytest

from lattice_agent import tracing

COLLECTOR_URL = "http://127.0.0.1:4318"


def test_apply_settings_turns_on_http_tracing_to_the_default_endpoint() -> None:
    env: dict[str, str] = {}

    is_enabled = tracing.apply_settings(env, default_endpoint=COLLECTOR_URL)

    assert is_enabled
    assert env == {
        "OTEL_EXPORTER_OTLP_ENDPOINT": COLLECTOR_URL,
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "OPENHANDS_SUPPRESS_BANNER": "1",
    }


def test_apply_settings_keeps_the_endpoint_and_protocol_of_the_env() -> None:
    env = {
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://collector.internal:4318",
        "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL": "grpc",
    }

    is_enabled = tracing.apply_settings(env, default_endpoint=COLLECTOR_URL)

    assert is_enabled
    assert tracing.read_endpoint(env) == "http://collector.internal:4318"
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" not in env
    assert "OTEL_EXPORTER_OTLP_PROTOCOL" not in env


def test_apply_settings_without_an_endpoint_leaves_tracing_off() -> None:
    env: dict[str, str] = {}

    is_enabled = tracing.apply_settings(env)

    assert not is_enabled
    assert tracing.read_endpoint(env) is None
    assert "OTEL_EXPORTER_OTLP_PROTOCOL" not in env


@pytest.mark.parametrize("laminar_key", ["LMNR_PROJECT_API_KEY", "LMNR_BASE_URL"])
def test_apply_settings_refuses_laminar_export(laminar_key: str) -> None:
    env = {laminar_key: "set-by-test"}

    with pytest.raises(tracing.TracingError, match=f"unset {laminar_key}"):
        tracing.apply_settings(env, default_endpoint=COLLECTOR_URL)


def test_configure_refuses_to_run_after_the_sdk_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "openhands.sdk", sys.modules[__name__])

    with pytest.raises(tracing.TracingError, match=r"before openhands\.sdk"):
        tracing.configure({})


def test_read_metadata_names_the_harness_version() -> None:
    assert tracing.read_metadata({}) == {"harness_version": version("lattice-agent")}


@pytest.mark.parametrize("environment", ["e2e", "staging_2", "x" * 40])
def test_read_metadata_names_the_langfuse_environment(environment: str) -> None:
    env = {tracing.ENVIRONMENT_KEY: environment}

    metadata = tracing.read_metadata(env)

    assert metadata == {
        "harness_version": version("lattice-agent"),
        "environment": environment,
    }


@pytest.mark.parametrize(
    "environment", ["Production", "e2e tests", "langfuse-e2e", "x" * 41]
)
def test_read_metadata_refuses_an_environment_that_langfuse_refuses(
    environment: str,
) -> None:
    env = {tracing.ENVIRONMENT_KEY: environment}

    with pytest.raises(tracing.TracingError, match="is not a Langfuse environment"):
        tracing.read_metadata(env)
