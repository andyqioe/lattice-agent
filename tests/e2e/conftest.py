"""Fixtures of the end-to-end tests: the Langfuse API and a scripted LLM."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import langfuse_api
import pytest
from mock_llm import MockLLM


@pytest.fixture(scope="module")
def langfuse() -> Iterator[httpx.Client]:
    with langfuse_api.connect() as client:
        yield client


@pytest.fixture
def mock_llm(request: pytest.FixtureRequest) -> Iterator[MockLLM]:
    """Serves the script that the test gives with indirect parametrization."""
    server = MockLLM(request.param)
    server.start()
    yield server
    server.stop()
