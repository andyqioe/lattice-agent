"""The runner of the retrieval eval plans, runs, and saves episodes.

These tests run no agent. tests/mcpfs/test_retrieval_runs.py runs episodes
with a scripted LLM.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from evals.retrieval.queries import load_requests
from evals.retrieval.run import (
    Arm,
    Budget,
    Episode,
    Result,
    RunError,
    Settings,
    check_arms,
    load_results,
    plan_episodes,
    read_settings,
    run_all,
    sample_requests,
)


def test_plan_keeps_the_arms_of_a_request_together() -> None:
    requests = load_requests()[:4]

    episodes = plan_episodes(requests, list(Arm), repeats=2, seed=1)

    assert len(episodes) == 4 * 2 * 3
    blocks = [episodes[i : i + 3] for i in range(0, len(episodes), 3)]
    for block in blocks:
        assert len({(e.request.id, e.repeat) for e in block}) == 1
        assert {e.arm for e in block} == set(Arm)
    keys = {e.key for e in episodes}
    assert keys == {(r.id, arm, k) for r in requests for arm in Arm for k in (0, 1)}


def test_plan_order_follows_the_seed() -> None:
    requests = load_requests()[:10]

    first = plan_episodes(requests, list(Arm), repeats=1, seed=1)
    again = plan_episodes(requests, list(Arm), repeats=1, seed=1)
    other = plan_episodes(requests, list(Arm), repeats=1, seed=2)

    assert [e.key for e in first] == [e.key for e in again]
    assert [e.key for e in first] != [e.key for e in other]


def test_sample_follows_the_seed() -> None:
    requests = load_requests()

    sample = sample_requests(requests, 30, seed=3)

    assert len({r.id for r in sample}) == 30
    assert sample == sample_requests(requests, 30, seed=3)
    assert sample_requests(requests, None, seed=3) == list(requests)


def test_arm_options() -> None:
    mount = Path("/tmp/episode/mcp")

    assert Arm.NATIVE.cli_options(mount) == ["--mcp-mode", "native"]
    assert Arm.SEMANTIC.cli_options(mount) == [
        *["--mcp-mode", "mcpfs", "--mcp-search", "semantic"],
        *["--mcp-mount", "/tmp/episode/mcp"],
    ]


def test_budget_counts_the_cost_of_results(
    make_result: Callable[..., Result],
) -> None:
    budget = Budget(1.0, [make_result("a", cost_usd=0.6)])

    assert not budget.is_spent
    budget.add(make_result("b", cost_usd=0.5))
    assert budget.is_spent
    assert budget.spent_usd == pytest.approx(1.1)
    assert not Budget(None, [make_result("a", cost_usd=9.0)]).is_spent


def test_budget_needs_a_price(make_result: Callable[..., Result]) -> None:
    """The cap cannot work when LiteLLM has no price for the model."""
    free = make_result("a", cost_usd=0.0, llm_calls=2)

    capped = Budget(1.0, [free])
    uncapped = Budget(None, [free])

    assert capped.is_spent
    assert capped.problem is not None
    assert "test-model" in capped.problem
    assert uncapped.problem is None


def test_run_all_saves_every_episode(make_result: Callable[..., Result]) -> None:
    episodes = plan_episodes(load_requests()[:5], list(Arm), repeats=1, seed=0)
    saved: list[Result] = []

    def run_one(episode: Episode) -> Result:
        return make_result(episode.request.id, arm=episode.arm, repeat=episode.repeat)

    run_all(episodes, run_one, saved.append, workers=4, budget=Budget(None, []))

    assert sorted(r.key for r in saved) == sorted(e.key for e in episodes)


def test_run_all_stops_at_the_cap(make_result: Callable[..., Result]) -> None:
    episodes = plan_episodes(load_requests()[:5], list(Arm), repeats=1, seed=0)
    saved: list[Result] = []

    def run_one(episode: Episode) -> Result:
        return make_result(episode.request.id, arm=episode.arm, cost_usd=0.4)

    run_all(episodes, run_one, saved.append, workers=1, budget=Budget(1.0, []))

    assert len(saved) == 3


def test_read_settings_needs_a_model() -> None:
    with pytest.raises(RunError, match="LLM_MODEL"):
        read_settings({}, 15, 300.0, Path("evals/retrieval/queries.json"))


def test_check_arms(settings: Settings) -> None:
    with pytest.raises(RunError, match="mcpfs-fusefs"):
        check_arms([Arm.NATIVE, Arm.LITERAL], settings, {})
    mounted = settings.model_copy(update={"mcpfs_sha256": "fusefs"})
    with pytest.raises(RunError, match="MCPFS_SEMANTIC_MODEL"):
        check_arms([Arm.SEMANTIC], mounted, {})
    check_arms([Arm.NATIVE], settings, {})


def test_load_results(tmp_path: Path, make_result: Callable[..., Result]) -> None:
    path = tmp_path / "results.jsonl"
    result = make_result("a", ["sam_build"])
    path.write_text(result.model_dump_json() + "\n")

    assert load_results(path) == [result]
    assert load_results(tmp_path / "none.jsonl") == []
