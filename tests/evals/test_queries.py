"""The requests of the retrieval eval follow the rules of the suite."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from evals.retrieval.catalog import load_catalog
from evals.retrieval.queries import (
    Group,
    Request,
    check_requests,
    hash_queries,
    load_requests,
)


def _entry(
    group: str, expected: str | None, decoys: list[str], query: str = "Build my app."
) -> dict[str, object]:
    """Returns a request as queries.json gives it."""
    return {
        "id": "test",
        "group": group,
        "expected": expected,
        "decoys": decoys,
        "query": query,
    }


def test_suite_rules() -> None:
    assert check_requests(load_requests(), load_catalog()) == []


def test_load_keeps_tool_names(tmp_path: Path) -> None:
    path = tmp_path / "queries.json"
    path.write_text(
        json.dumps([_entry("close", "tools/sam_build", ["tools/delete_app"])])
    )

    [request] = load_requests(path)

    assert request.label == "sam_build"
    assert request.decoys == ("delete_app",)


def test_load_refuses_names_without_tool_dir(tmp_path: Path) -> None:
    path = tmp_path / "queries.json"
    path.write_text(json.dumps([_entry("close", "sam_build", [])]))

    with pytest.raises(ValidationError, match="tools/"):
        load_requests(path)


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        (
            _entry("verbatim", "tools/sam_build", [], "Builds an app with Terraform."),
            "test: the query is not in the sam_build description",
        ),
        (
            _entry(
                "zero_overlap",
                "tools/sam_build",
                [],
                "Package my serverless functions.",
            ),
            "test: the query shares words with sam_build: functions, serverless",
        ),
        (
            _entry("close", "tools/sam_deploy", []),
            "test: sam_deploy is not in the catalog",
        ),
        (
            _entry("close", "tools/sam_build", ["tools/sam_build"]),
            "test: the label is also a decoy",
        ),
        (
            _entry("unrelated", "tools/sam_build", []),
            "test: the label sam_build does not agree with the group unrelated",
        ),
        (
            _entry("indirect", None, []),
            "test: the label None does not agree with the group indirect",
        ),
        (
            {
                **_entry("zero_overlap", "tools/sam_build", [], "Pack it."),
                "strict_zero": True,
            },
            "test: the query shares words with sam_build: it",
        ),
        (
            _entry("close", "tools/sam_build", []),
            "sam_build is the label of too few requests: 1, not 2 or more",
        ),
        (
            _entry("close", "tools/sam_build", []),
            "the group close has the wrong number of requests: 1, not 38",
        ),
    ],
    ids=[
        "verbatim",
        "zero-overlap",
        "unknown-tool",
        "label-decoy",
        "unrelated-label",
        "no-label",
        "strict-zero",
        "few-labels",
        "group-size",
    ],
)
def test_check_finds_broken_rules(entry: dict[str, object], problem: str) -> None:
    request = Request.model_validate(entry)

    problems = check_requests([request], load_catalog())

    assert problem in problems


def test_check_finds_repeated_ids() -> None:
    request = Request.model_validate(_entry("close", "tools/sam_build", []))

    problems = check_requests([request, request], load_catalog())

    assert "the id test is in 2 requests" in problems


def test_groups_split_answerable_requests() -> None:
    answerable = {group for group in Group if group.is_answerable}

    assert answerable == {
        Group.VERBATIM,
        Group.CLOSE,
        Group.INDIRECT,
        Group.ZERO_OVERLAP,
    }


def test_hash_queries_ignores_labels() -> None:
    requests = load_requests()
    first = requests[0]
    relabeled = first.model_copy(
        update={"group": Group.UNRELATED, "label": None, "decoys": ()}
    )
    reworded = first.model_copy(update={"query": first.query + " Now."})

    assert hash_queries([relabeled, *requests[1:]]) == hash_queries(requests)
    assert hash_queries([reworded, *requests[1:]]) != hash_queries(requests)
    assert hash_queries(requests[::-1]) != hash_queries(requests)
