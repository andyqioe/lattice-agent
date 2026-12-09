"""Fixtures of the retrieval eval tests: results that no agent made."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Final

import pytest

from evals.retrieval.run import (
    TASK_LINE,
    Arm,
    Call,
    Command,
    End,
    Outcome,
    Result,
    Settings,
    Usage,
)

SETTINGS: Final = Settings(
    model="test-model",
    max_steps=15,
    timeout_s=300.0,
    task_line=TASK_LINE,
    catalog_sha256="catalog",
    queries_sha256="queries",
    harness_commit="test",
    mcpfs_sha256=None,
)
# The ends of episodes that have an outcome.
_WITH_OUTCOME: Final = (End.FINISHED, End.STOPPED)


@pytest.fixture
def settings() -> Settings:
    """Returns the settings of the results of make_result."""
    return SETTINGS


@pytest.fixture
def make_result() -> Callable[..., Result]:
    """Returns a factory of results, with the tools that the episode called."""

    def _make(
        request_id: str,
        tools: Sequence[str] = (),
        arm: Arm = Arm.NATIVE,
        *,
        repeat: int = 0,
        end: End = End.FINISHED,
        cost_usd: float = 0.01,
        llm_calls: int = 2,
        commands: Sequence[tuple[str, str]] = (),
    ) -> Result:
        usage = Usage(
            llm_calls=llm_calls,
            input_tokens=1000 * llm_calls,
            cache_read_tokens=0,
            cache_write_tokens=0,
            output_tokens=100 * llm_calls,
            cost_usd=cost_usd,
        )
        outcome = Outcome(
            conversation_id="test",
            status="finished",
            answer="done",
            usage=usage,
            commands=tuple(Command(line=line, output=out) for line, out in commands),
        )
        has_outcome = end in _WITH_OUTCOME
        return Result(
            request_id=request_id,
            arm=arm,
            repeat=repeat,
            end=end,
            exit_code=0 if has_outcome else None,
            wall_s=10.0,
            calls=tuple(_call(tool) for tool in tools),
            outcome=outcome if has_outcome else None,
            stderr_tail="",
            settings=SETTINGS,
        )

    return _make


def _call(tool: str) -> Call:
    return Call(
        time=datetime(2026, 1, 1, tzinfo=UTC), server="test", tool=tool, arguments={}
    )
