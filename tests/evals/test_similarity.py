"""The similarity scores of the catalog, and the tiers of the tools."""

from __future__ import annotations

from collections import Counter

import pytest

from evals.retrieval import similarity
from evals.retrieval.catalog import CATALOG_PATH, EMPTY_SCHEMA, Tool, load_catalog
from evals.retrieval.similarity import Neighbor, Tier


def test_tokenize() -> None:
    words = similarity.tokenize("getHTTPResponse_code describe-cache Ünïcode")

    assert words == ["get", "http", "response", "code", "describe", "cache", "ünïcode"]


def test_score_pairs() -> None:
    tools = [
        _make_tool("alpha", "glue tables partitions"),
        _make_tool("beta", "glue tables partitions"),
        _make_tool("gamma", "gmail labels filters"),
    ]

    scores = similarity.score_pairs(tools)

    assert scores["alpha", "beta"] == pytest.approx(scores["beta", "alpha"])
    assert scores["alpha", "gamma"] == 0.0
    assert scores["alpha", "beta"] > scores["beta", "gamma"]


@pytest.mark.parametrize(
    ("score", "tier"),
    [
        (0.58, Tier.NEAR_DUPLICATE),
        (0.30, Tier.NEAR_DUPLICATE),
        (0.2999, Tier.RELATED),
        (0.15, Tier.RELATED),
        (0.1499, Tier.ISOLATED),
        (0.0, Tier.ISOLATED),
    ],
)
def test_tier(score: float, tier: Tier) -> None:
    assert Neighbor("other", score).tier is tier


def test_catalog_tiers() -> None:
    """The catalog has the planned mix of 20 near-duplicate, 18 related, and 12
    isolated tools."""
    neighbors = similarity.find_neighbors(load_catalog())

    tiers = Counter(neighbor.tier for neighbor in neighbors.values())

    assert tiers == {Tier.NEAR_DUPLICATE: 20, Tier.RELATED: 18, Tier.ISOLATED: 12}


def test_report_is_current() -> None:
    report = CATALOG_PATH.with_name("similarity.md").read_text()

    assert report == similarity.render_report(load_catalog())


def _make_tool(name: str, description: str) -> Tool:
    return Tool(
        name=name,
        description=description,
        input_schema=EMPTY_SCHEMA,
        server="test",
        project="test",
        version="1",
        file="server.py",
        line=1,
    )
