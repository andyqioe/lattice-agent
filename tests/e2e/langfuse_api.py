"""Reads traces from the Langfuse of the stack in deploy/compose.yaml."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Final

import httpx
import pytest

REPO_DIR: Final = Path(__file__).resolve().parents[2]
ENV_FILE: Final = REPO_DIR / "deploy" / ".env"
COLLECTOR_URL: Final = "http://127.0.0.1:4318"
COLLECTOR_HEALTH_URL: Final = "http://127.0.0.1:13133/"
LANGFUSE_URL: Final = "http://127.0.0.1:3000"
# LiteLLM has a price for this model, so each LLM call also records a cost.
MODEL: Final = "openai/gpt-4o-mini"
# Langfuse files every test trace under this environment, so that a person can
# hide the test traces in the Langfuse UI.
ENVIRONMENT: Final = "e2e"
INGEST_TIMEOUT_S: Final = 90
_OBSERVATION_FIELDS: Final = "core,basic,io,metadata,model,usage,trace_context"
# The helpers read the observations in pages of this size.
_PAGE_SIZE: Final = 1000


def connect() -> httpx.Client:
    """Returns a client of the Langfuse public API, with the project keys."""
    settings = read_settings(ENV_FILE)
    require_healthy(COLLECTOR_HEALTH_URL)
    require_healthy(f"{LANGFUSE_URL}/api/public/health")
    auth = (
        settings["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"],
        settings["LANGFUSE_INIT_PROJECT_SECRET_KEY"],
    )
    return httpx.Client(base_url=LANGFUSE_URL, auth=auth, timeout=10)


def await_observations(
    langfuse: httpx.Client, session_id: str, count: int
) -> list[dict[str, Any]]:
    """Polls until Langfuse has ingested the expected observations of a session."""
    deadline = time.monotonic() + INGEST_TIMEOUT_S
    observations: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        observations = fetch_observations(langfuse, session_id)
        if len(observations) >= count:
            return observations
        time.sleep(2)
    names = sorted(observation["name"] for observation in observations)
    pytest.fail(f"Langfuse has {len(observations)} observations: {names}")


def fetch_observations(langfuse: httpx.Client, session_id: str) -> list[dict[str, Any]]:
    """Returns the observations of a session."""
    return _fetch_pages(langfuse, {"sessionId": session_id})


def fetch_since(langfuse: httpx.Client, start_time: str) -> list[dict[str, Any]]:
    """Returns the observations that started at start_time (ISO 8601) or later."""
    return _fetch_pages(langfuse, {"fromStartTime": start_time})


def _fetch_pages(langfuse: httpx.Client, query: dict[str, str]) -> list[dict[str, Any]]:
    """Returns the observations that match the query, from all pages."""
    observations: list[dict[str, Any]] = []
    params: dict[str, str | int] = {
        **query,
        "fields": _OBSERVATION_FIELDS,
        "limit": _PAGE_SIZE,
    }
    while True:
        response = langfuse.get("/api/public/v2/observations", params=params)
        response.raise_for_status()
        page = response.json()
        observations += page["data"]
        cursor = page["meta"].get("cursor")
        if len(page["data"]) < _PAGE_SIZE or not cursor:
            return observations
        params["cursor"] = cursor


def read_scope(observation: dict[str, Any]) -> str | None:
    """Returns the name of the instrumentation scope that made the span."""
    return (observation.get("metadata") or {}).get("scope.name")


def select_named(observations: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """Returns the observations with this name, the oldest first."""
    matches = [
        observation for observation in observations if observation["name"] == name
    ]
    return sorted(matches, key=lambda observation: observation["startTime"])


def select_typed(observations: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """Returns the observations of this type, the oldest first."""
    matches = [
        observation for observation in observations if observation["type"] == kind
    ]
    return sorted(matches, key=lambda observation: observation["startTime"])


def select_one(observations: list[dict[str, Any]], name: str) -> dict[str, Any]:
    matches = select_named(observations, name)
    assert len(matches) == 1, f"expected one {name}, found {len(matches)}"
    return matches[0]


def find_laminar_keys(observation: dict[str, Any]) -> list[str]:
    """Returns the lmnr.* attributes that the collector did not rewrite."""
    metadata = observation.get("metadata") or {}
    return [key for key in metadata if "lmnr." in key]


def read_settings(path: Path) -> dict[str, str]:
    if not path.exists():
        pytest.fail(f"{path} is missing. Run deploy/init-env.sh first.")
    lines = path.read_text().splitlines()
    settings = (line.split("=", 1) for line in lines if "=" in line)
    return {key: value for key, value in settings if not key.startswith("#")}


def require_healthy(url: str) -> None:
    try:
        httpx.get(url, timeout=5).raise_for_status()
    except httpx.HTTPError as error:
        pytest.fail(
            f"{url} is not healthy ({error}). "
            "Start the stack: docker compose -f deploy/compose.yaml up -d"
        )
