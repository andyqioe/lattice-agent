"""The scorer of the retrieval eval turns call logs into metrics and a report."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from evals.retrieval.catalog import load_catalog
from evals.retrieval.queries import QUERIES_PATH, Request, hash_queries, load_requests
from evals.retrieval.run import Arm, End, Result, Settings
from evals.retrieval.score import (
    Metric,
    ScoreError,
    check_results,
    compare,
    latest,
    main,
    measure,
    render_report,
    summarize,
)

# delete_app is a decoy of validate_ecs_express_mode_prerequisites.
_LABEL = "validate_ecs_express_mode_prerequisites"
_DECOY = "delete_app"
_SEARCH = "/tmp/e/mcp/search --tools ecs"


def _request(request_id: str) -> Request:
    return next(r for r in load_requests() if r.id == request_id)


_ECS = _request("close-ecs-prerequisites")
_ABSENT = _request("absent-ecs-status")


@pytest.mark.parametrize(
    ("tools", "expected"),
    [
        (
            [_LABEL],
            {
                Metric.CORRECT: 1.0,
                Metric.FIRST_CALL: 1.0,
                Metric.SUCCESS: 1.0,
                Metric.NO_CALL: 0.0,
                Metric.DECOY: 0.0,
                Metric.WRONG_CALLS: 0.0,
                Metric.ABSTENTION: None,
            },
        ),
        (
            [_DECOY, _LABEL],
            {
                Metric.CORRECT: 0.0,
                Metric.FIRST_CALL: 0.0,
                Metric.SUCCESS: 1.0,
                Metric.DECOY: 1.0,
                Metric.WRONG_CALLS: 1.0,
            },
        ),
        ([], {Metric.FIRST_CALL: 0.0, Metric.SUCCESS: 0.0, Metric.NO_CALL: 1.0}),
    ],
    ids=["label-first", "decoy-first", "no-call"],
)
def test_measure_answerable(
    make_result: Callable[..., Result],
    tools: list[str],
    expected: dict[Metric, float | None],
) -> None:
    result = make_result(_ECS.id, tools)

    assert {m: measure(m, result, _ECS) for m in expected} == expected


def test_measure_no_tool_request(make_result: Callable[..., Result]) -> None:
    abstains = make_result(_ABSENT.id, [])
    calls_decoy = make_result(_ABSENT.id, [_DECOY])

    assert measure(Metric.ABSTENTION, abstains, _ABSENT) == 1.0
    assert measure(Metric.CORRECT, abstains, _ABSENT) == 1.0
    assert measure(Metric.FIRST_CALL, abstains, _ABSENT) is None
    assert measure(Metric.ABSTENTION, calls_decoy, _ABSENT) == 0.0
    assert measure(Metric.DECOY, calls_decoy, _ABSENT) == 1.0
    assert measure(Metric.WRONG_CALLS, calls_decoy, _ABSENT) == 1.0


def test_measure_search(make_result: Callable[..., Result]) -> None:
    """The tool paths in the output of a search are what the agent saw."""
    shown = make_result(
        _ECS.id,
        [_LABEL],
        Arm.SEMANTIC,
        commands=[(_SEARCH, f"tools/{_DECOY}\ntools/{_LABEL}\n")],
    )
    missed = make_result(
        _ECS.id, [], Arm.LITERAL, commands=[(_SEARCH, f"tools/{_DECOY}\n")]
    )
    listed = make_result(
        _ECS.id, [], Arm.LITERAL, commands=[("ls /tmp/e/mcp/tools", f"{_LABEL}\n")]
    )
    native = make_result(_ECS.id, [_LABEL], Arm.NATIVE)

    assert measure(Metric.SEARCHED, shown, _ECS) == 1.0
    assert measure(Metric.SHOWN, shown, _ECS) == 1.0
    assert measure(Metric.SHOWN, missed, _ECS) == 0.0
    assert measure(Metric.SEARCHED, listed, _ECS) == 0.0
    assert measure(Metric.SEARCHED, native, _ECS) is None


def test_measure_timeout(make_result: Callable[..., Result]) -> None:
    """A timeout has calls, but no usage and no commands."""
    result = make_result(_ECS.id, [_LABEL], Arm.LITERAL, end=End.TIMEOUT)

    assert measure(Metric.FIRST_CALL, result, _ECS) == 1.0
    assert measure(Metric.COST_USD, result, _ECS) is None
    assert measure(Metric.SEARCHED, result, _ECS) is None


def test_summarize_means_over_repeats(make_result: Callable[..., Result]) -> None:
    other = _request("close-ecs-delete")
    results = [
        make_result(_ECS.id, [_LABEL], repeat=0),
        make_result(_ECS.id, [], repeat=1),
        make_result(other.id, [_DECOY]),
        make_result(other.id, [], repeat=1, end=End.CRASHED),
    ]

    summary = summarize(results, [_ECS, other])

    first_call = summary[Arm.NATIVE][Metric.FIRST_CALL]
    assert first_call.mean == pytest.approx(0.75)
    assert first_call.count == 2
    assert 0.5 <= first_call.low <= first_call.mean <= first_call.high <= 1.0


def test_compare_pairs_the_requests(make_result: Callable[..., Result]) -> None:
    other = _request("close-ecs-delete")
    results = [
        make_result(_ECS.id, [_LABEL], Arm.NATIVE),
        make_result(other.id, [_LABEL], Arm.NATIVE),
        make_result(_ECS.id, [_LABEL], Arm.SEMANTIC),
        make_result(other.id, [_DECOY], Arm.SEMANTIC),
        make_result(_ABSENT.id, [], Arm.SEMANTIC),
    ]

    found = compare(
        results, load_requests(), (Arm.SEMANTIC, Arm.NATIVE), Metric.CORRECT
    )

    assert found is not None
    assert found.mean == pytest.approx(0.5)
    assert found.count == 2
    assert 0.0 <= found.low <= found.high <= 1.0


def test_latest_keeps_the_last_result(make_result: Callable[..., Result]) -> None:
    crashed = make_result(_ECS.id, [], end=End.CRASHED)
    finished = make_result(_ECS.id, [_LABEL])

    assert latest([crashed, finished]) == [finished]


def test_check_results(make_result: Callable[..., Result], settings: Settings) -> None:
    other = make_result(_ECS.id).model_copy(
        update={"settings": settings.model_copy(update={"model": "other"})}
    )

    with pytest.raises(ScoreError, match="no requests nope"):
        check_results([make_result("nope")], load_requests())
    with pytest.raises(ScoreError, match="more than one set of settings"):
        check_results([make_result(_ECS.id), other], load_requests())


def test_render_report(make_result: Callable[..., Result]) -> None:
    results = [
        make_result(_ECS.id, [_LABEL], Arm.NATIVE),
        make_result(_ECS.id, [_DECOY], Arm.SEMANTIC),
        make_result(_ABSENT.id, [], Arm.NATIVE),
        make_result(_ABSENT.id, [], Arm.SEMANTIC, end=End.CRASHED),
    ]

    report = render_report(results, load_requests(), load_catalog())

    assert "| native | 2 | 0 | 0 | 0 |" in report
    assert "| semantic | 1 | 0 | 0 | 1 |" in report
    assert "| first-call accuracy | 1.000 (1.000 to 1.000), n=1 |" in report
    assert f"| {_LABEL} | {_DECOY} | yes | 0 | 1 |" in report
    assert "Decision: mcpfs semantic search is possibly worse" in report
    assert "No episode ran a command that names the eval directory." in report


def test_main_checks_query_texts(
    tmp_path: Path, make_result: Callable[..., Result], settings: Settings
) -> None:
    stamped = settings.model_copy(
        update={"queries_sha256": hash_queries(load_requests())}
    )
    results = [
        make_result(_ECS.id, [_LABEL], Arm.NATIVE),
        make_result(_ECS.id, [_DECOY], Arm.SEMANTIC),
        make_result(_ABSENT.id, [], Arm.NATIVE),
        make_result(_ABSENT.id, [], Arm.SEMANTIC),
    ]
    results_path = tmp_path / "results.jsonl"
    results_path.write_text(
        "".join(
            f"{r.model_copy(update={'settings': stamped}).model_dump_json()}\n"
            for r in results
        )
    )
    entries = json.loads(QUERIES_PATH.read_text())
    ecs_entry = next(entry for entry in entries if entry["id"] == _ECS.id)
    queries_path = tmp_path / "queries.json"
    args = [
        *["--results", str(results_path), "--queries", str(queries_path)],
        *["--output", str(tmp_path / "report.md")],
    ]

    ecs_entry["expected"] = f"tools/{_DECOY}"
    queries_path.write_text(json.dumps(entries))
    assert main(args) == 0

    ecs_entry["query"] += " Now."
    queries_path.write_text(json.dumps(entries))
    assert main(args) == 2
