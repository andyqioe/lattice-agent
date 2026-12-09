"""Scores how similar the tools of the catalog are, and gives each tool a tier.

    uv run python -m evals.retrieval.similarity

The command writes the report similarity.md next to catalog.json.

The score of two tools is the cosine of their TF-IDF vectors. A vector holds
the words of the tool name and description, with the tokenizer and the stop
words of mcpfs examples/semantic-search/evaluate.py: Unicode case folding, and
snake_case and camelCase split into words, without stemming. A word in a tool
weighs (1 + ln n) * ln(N / d): n times in the tool, N tools, d tools with the
word. So the scores show the words that grep and the literal search can use.

Each tool gets a tier from the score of its nearest neighbor. The cut points
were set on the 62 tools of 200 to 300 words in the scanned packages, before
the selection of the 50 catalog tools.
"""

from __future__ import annotations

import argparse
import itertools
import math
import re
import statistics
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from evals.retrieval.catalog import CATALOG_PATH, Tool, load_catalog

# The stop words of mcpfs examples/semantic-search/evaluate.py.
STOP_WORDS: Final = frozenset(
    # The same text as in evaluate.py, so the two lists are easy to compare.
    """a an the and or but if so as at by for from in into of on onto to
with without that than this these those it its is are am was were be been being
do does did have has had can could may might should will would i me my we our
you your they their them he she his her who which what when where why how
each any all some both more most also only just then there here""".split()  # noqa: SIM905
)
_LOWER_UPPER: Final = re.compile(r"([a-z0-9])([A-Z])")
_UPPER_WORD: Final = re.compile(r"([A-Z])([A-Z][a-z])")
_WORD: Final = re.compile(r"[^\W_]+")
_HISTOGRAM_BIN: Final = 0.05
_BAR_PAIRS: Final = 10


class Tier(StrEnum):
    """How close the nearest neighbor of a tool is."""

    NEAR_DUPLICATE = "near_duplicate"
    RELATED = "related"
    ISOLATED = "isolated"


# The lowest nearest-neighbor score of each tier, highest first.
TIER_FLOORS: Final = (
    (0.30, Tier.NEAR_DUPLICATE),
    (0.15, Tier.RELATED),
    (-math.inf, Tier.ISOLATED),
)


@dataclass(frozen=True)
class Neighbor:
    """The most similar other tool of a tool."""

    name: str
    score: float

    @property
    def tier(self) -> Tier:
        return next(tier for floor, tier in TIER_FLOORS if self.score >= floor)


def tokenize(text: str) -> list[str]:
    """Splits text into case-folded words, as the mcpfs evaluate.py does."""
    text = _LOWER_UPPER.sub(r"\1 \2", text)
    text = _UPPER_WORD.sub(r"\1 \2", text)
    return _WORD.findall(text.casefold())


def tool_words(tool: Tool) -> list[str]:
    """Returns the words of the tool name and description, as evaluate.py does."""
    return tokenize(f"{tool.name} {tool.description}")


def score_pairs(tools: Sequence[Tool]) -> dict[tuple[str, str], float]:
    """Returns the score of each pair of tools, in both orders of the pair."""
    vectors = _weigh_words(tools)
    scores: dict[tuple[str, str], float] = {}
    for first, second in itertools.combinations(vectors, 2):
        score = _cosine(vectors[first], vectors[second])
        scores[first, second] = scores[second, first] = score
    return scores


def find_neighbors(tools: Sequence[Tool]) -> dict[str, Neighbor]:
    """Returns the nearest neighbor of each tool, by tool name."""
    scores = score_pairs(tools)
    names = [tool.name for tool in tools]
    return {name: _find_neighbor(name, names, scores) for name in names}


def render_report(tools: Sequence[Tool]) -> str:
    """Returns the similarity report of the catalog, in Markdown."""
    scores = score_pairs(tools)
    neighbors = find_neighbors(tools)
    pairs = {tuple(sorted(pair)): score for pair, score in scores.items()}
    top = max(pairs, key=lambda pair: pairs[pair])
    bottom = min(pairs, key=lambda pair: pairs[pair])
    tiers = Counter(neighbor.tier for neighbor in neighbors.values())
    lines = [
        "# Similarity of the catalog tools",
        "",
        "similarity.py writes this file from catalog.json. Do not edit it.",
        "",
        f"The {len(tools)} tools make {len(pairs)} pairs. The most similar pair "
        f"scores {pairs[top]:.3f} ({_join(top)}), the median pair "
        f"{statistics.median(pairs.values()):.3f}, and the least similar pair "
        f"{pairs[bottom]:.4f} ({_join(bottom)}).",
        "",
        "| Tier | Nearest-neighbor score | Tools |",
        "| --- | --- | ---: |",
        *_render_tiers(tiers),
        "",
        "## Pair scores",
        "",
        f"Each mark is {_BAR_PAIRS} pairs or part of {_BAR_PAIRS} pairs.",
        "",
        "```",
        *_render_histogram(list(pairs.values())),
        "```",
        "",
        "## Nearest neighbors",
        "",
        "| Tool | Server | Tier | Nearest neighbor | Score |",
        "| --- | --- | --- | --- | ---: |",
    ]
    ranked = sorted(tools, key=lambda tool: (-neighbors[tool.name].score, tool.name))
    lines += [
        f"| `{tool.name}` | {tool.server} | {neighbors[tool.name].tier} | "
        f"`{neighbors[tool.name].name}` | {neighbors[tool.name].score:.3f} |"
        for tool in ranked
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="similarity", description=__doc__)
    parser.add_argument("--catalog", type=Path, default=CATALOG_PATH)
    parser.add_argument(
        "--output",
        type=Path,
        default=CATALOG_PATH.with_name("similarity.md"),
        help="the report file (default: similarity.md next to catalog.json)",
    )
    args = parser.parse_args(argv)
    args.output.write_text(render_report(load_catalog(args.catalog)))
    return 0


def _weigh_words(tools: Sequence[Tool]) -> dict[str, dict[str, float]]:
    """Returns the unit TF-IDF vector of each tool, by tool name."""
    counts = {
        tool.name: Counter(word for word in tool_words(tool) if word not in STOP_WORDS)
        for tool in tools
    }
    tool_counts = Counter(word for words in counts.values() for word in words)
    weights = {
        word: math.log(len(tools) / count) for word, count in tool_counts.items()
    }
    return {name: _weigh_tool(words, weights) for name, words in counts.items()}


def _weigh_tool(words: Counter[str], weights: Mapping[str, float]) -> dict[str, float]:
    vector = {
        word: (1 + math.log(count)) * weights[word] for word, count in words.items()
    }
    norm = math.sqrt(sum(weight * weight for weight in vector.values())) or 1.0
    return {word: weight / norm for word, weight in vector.items()}


def _cosine(first: Mapping[str, float], second: Mapping[str, float]) -> float:
    return sum(weight * second.get(word, 0.0) for word, weight in first.items())


def _find_neighbor(
    name: str, names: Sequence[str], scores: Mapping[tuple[str, str], float]
) -> Neighbor:
    others = [other for other in names if other != name]
    nearest = max(others, key=lambda other: (scores[name, other], other))
    return Neighbor(nearest, scores[name, nearest])


def _render_tiers(tiers: Counter[Tier]) -> list[str]:
    ceilings = [math.inf, *(floor for floor, _ in TIER_FLOORS[:-1])]
    lines = []
    for (floor, tier), ceiling in zip(TIER_FLOORS, ceilings, strict=True):
        low = "" if floor == -math.inf else f"{floor:.2f} or more"
        high = "" if ceiling == math.inf else f"under {ceiling:.2f}"
        lines.append(
            f"| {tier} | {', '.join(filter(None, [low, high]))} | {tiers[tier]} |"
        )
    return lines


def _render_histogram(scores: Sequence[float]) -> list[str]:
    bins = Counter(math.floor(score / _HISTOGRAM_BIN) for score in scores)
    lines = []
    for index in range(max(bins) + 1):
        low = index * _HISTOGRAM_BIN
        marks = "#" * math.ceil(bins[index] / _BAR_PAIRS)
        lines.append(f"{low:.2f}-{low + _HISTOGRAM_BIN:.2f} {bins[index]:5} {marks}")
    return lines


def _join(pair: tuple[str, ...]) -> str:
    return " and ".join(f"`{name}`" for name in pair)


if __name__ == "__main__":
    sys.exit(main())
