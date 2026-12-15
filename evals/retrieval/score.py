"""Scores the results of the retrieval eval, and writes the report.

    uv run python -m evals.retrieval.score --results results.jsonl [--output FILE]

The scorer reads the tool calls from the call logs in the results, and the
labels from queries.json. It uses the last result of each episode, and leaves
out the crashed episodes. A request counts once in each arm: its value is the
mean over its repeats. The 95% intervals come from a bootstrap over requests,
and the differences between arms from a paired bootstrap over the requests that
both arms ran.

The search metrics read the terminal commands of the mcpfs arms. A command that
runs the search of the mount is a search, and the tool paths in its output are
the tools that the agent saw, in rank order.
"""

from __future__ import annotations

import argparse
import random
import re
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, assert_never

from evals.retrieval.catalog import Tool, load_catalog
from evals.retrieval.queries import (
    QUERIES_PATH,
    Group,
    Request,
    hash_queries,
    load_requests,
)
from evals.retrieval.run import Arm, Command, End, Result, load_results
from evals.retrieval.similarity import Tier, find_neighbors

CONFIDENCE: Final = 0.95
BOOTSTRAP_SAMPLES: Final = 2000
# mcpfs semantic search is not worse than native MCP if the lower end of the
# interval of (semantic - native) first-call accuracy is above the margin.
MARGIN: Final = -0.05
_EVAL_DIR: Final = Path(__file__).resolve().parent
# Text in a command that shows that the agent looked at the labels.
_LEAK_MARKERS: Final = (str(_EVAL_DIR), "queries.json")
# A command that runs the search of the mount, for example
# `cd /tmp/mcp && ./search --tools build`.
_SEARCH: Final = re.compile(r"(?:^|[\s;&|(])\S*/search(?=\s|$)")
# A tool path in a search output, for example tools/sam_build.
_TOOL_PATH: Final = re.compile(r"(?:^|/)tools/([^\s/]+)$", re.MULTILINE)
_TOP_CONFUSIONS: Final = 20
# The pairs of arms to compare, first minus second.
_PAIRS: Final = (
    (Arm.SEMANTIC, Arm.NATIVE),
    (Arm.LITERAL, Arm.NATIVE),
    (Arm.SEMANTIC, Arm.LITERAL),
)


class Metric(StrEnum):
    """A measure of one episode."""

    # The first tool call is the label, or a request that no tool can do ends
    # with no tool call.
    CORRECT = "correct"
    # The first tool call is the label.
    FIRST_CALL = "first-call accuracy"
    # The label is called at least once.
    SUCCESS = "success"
    # A request that a tool can do ends with no tool call.
    NO_CALL = "no-call rate"
    # The first tool call is a decoy of the request.
    DECOY = "decoy confusion"
    # The calls to tools that are not the label.
    WRONG_CALLS = "wrong calls"
    # A request that no tool can do ends with no tool call.
    ABSTENTION = "abstention accuracy"
    # The agent ran the search of the mount (mcpfs arms).
    SEARCHED = "searched"
    # A search output that the agent saw has the label (mcpfs arms).
    SHOWN = "search showed the label"
    LLM_CALLS = "LLM calls"
    INPUT_TOKENS = "input tokens"
    CACHE_READ_TOKENS = "cache read tokens"
    OUTPUT_TOKENS = "output tokens"
    COST_USD = "cost (USD)"
    WALL_S = "wall time (s)"


@dataclass(frozen=True)
class Estimate:
    """The mean of a metric over requests, and its 95% interval."""

    mean: float
    low: float
    high: float
    # The number of requests.
    count: int


class ScoreError(RuntimeError):
    """The results do not fit the queries."""


def measure(metric: Metric, result: Result, request: Request) -> float | None:
    """Returns the metric of one episode, or None where it does not apply."""
    label = request.label
    first = result.calls[0].tool if result.calls else None
    commands = result.outcome.commands if result.outcome else None
    usage = result.outcome.usage if result.outcome else None
    is_mounted = result.arm is not Arm.NATIVE and commands is not None
    match metric:
        case Metric.CORRECT:
            return float(first == label)
        case Metric.FIRST_CALL:
            return _apply(label is not None, first == label)
        case Metric.SUCCESS:
            calls_label = any(call.tool == label for call in result.calls)
            return _apply(label is not None, calls_label)
        case Metric.NO_CALL:
            return _apply(label is not None, not result.calls)
        case Metric.DECOY:
            return _apply(bool(request.decoys), first in request.decoys)
        case Metric.WRONG_CALLS:
            return float(sum(call.tool != label for call in result.calls))
        case Metric.ABSTENTION:
            return _apply(label is None, not result.calls)
        case Metric.SEARCHED:
            return _apply(is_mounted, bool(_rank_searches(commands or (), label)))
        case Metric.SHOWN:
            ranks = _rank_searches(commands or (), label)
            is_shown = any(rank is not None for rank in ranks)
            return _apply(is_mounted and label is not None, is_shown)
        case Metric.LLM_CALLS:
            return usage.llm_calls if usage else None
        case Metric.INPUT_TOKENS:
            return usage.input_tokens if usage else None
        case Metric.CACHE_READ_TOKENS:
            return usage.cache_read_tokens if usage else None
        case Metric.OUTPUT_TOKENS:
            return usage.output_tokens if usage else None
        case Metric.COST_USD:
            return usage.cost_usd if usage else None
        case Metric.WALL_S:
            return result.wall_s
        case _:
            assert_never(metric)


def latest(results: Sequence[Result]) -> list[Result]:
    """Returns the last result of each episode, in the order of the episodes."""
    return list({result.key: result for result in results}.values())


def summarize(
    results: Sequence[Result], requests: Sequence[Request], seed: int = 0
) -> dict[Arm, dict[Metric, Estimate]]:
    """Returns the estimate of each metric in each arm, without crashed episodes."""
    by_id = {request.id: request for request in requests}
    scored = _drop_crashed(results)
    summary: dict[Arm, dict[Metric, Estimate]] = {}
    for arm in _list_arms(scored):
        values = {m: _score_requests(scored, by_id, arm, m) for m in Metric}
        estimates = {m: _estimate(v, seed) for m, v in values.items()}
        summary[arm] = {m: e for m, e in estimates.items() if e is not None}
    return summary


def compare(
    results: Sequence[Result],
    requests: Sequence[Request],
    arms: tuple[Arm, Arm],
    metric: Metric,
    seed: int = 0,
) -> Estimate | None:
    """Returns the paired estimate of the first arm minus the second arm.

    It uses only the requests that both arms ran.
    """
    by_id = {request.id: request for request in requests}
    scored = _drop_crashed(results)
    first = _score_requests(scored, by_id, arms[0], metric)
    second = _score_requests(scored, by_id, arms[1], metric)
    shared = first.keys() & second.keys()
    return _estimate({key: first[key] - second[key] for key in shared}, seed)


def check_results(results: Sequence[Result], requests: Sequence[Request]) -> None:
    """Raises ScoreError when the results do not come from one run of the queries."""
    if not results:
        raise ScoreError("the results file has no results")
    settings = results[0].settings
    if any(result.settings != settings for result in results):
        raise ScoreError("the results have more than one set of settings")
    ids = {request.id for request in requests}
    unknown = sorted({r.request_id for r in results if r.request_id not in ids})
    if unknown:
        raise ScoreError(f"the queries have no requests {', '.join(unknown)}")


def render_report(
    results: Sequence[Result],
    requests: Sequence[Request],
    tools: Sequence[Tool],
    seed: int = 0,
) -> str:
    """Returns the report of the results in Markdown.

    results holds the last result of each episode, also the crashed ones.
    """
    by_id = {request.id: request for request in requests}
    settings = results[0].settings
    scored = _drop_crashed(results)
    arms = _list_arms(results)
    summary = summarize(results, requests, seed)
    tiers = {name: str(n.tier) for name, n in find_neighbors(tools).items()}
    lines = [
        "# Results of the retrieval eval",
        "",
        f"Model `{settings.model}`, at most {settings.max_steps} LLM calls and "
        f"{settings.timeout_s:.0f} s for each episode. Harness `"
        f"{settings.harness_commit}`, mcpfs-fusefs SHA-256 "
        f"`{(settings.mcpfs_sha256 or 'none')[:12]}`, catalog SHA-256 "
        f"`{settings.catalog_sha256[:12]}`, queries SHA-256 "
        f"`{settings.queries_sha256[:12]}`.",
        "",
        "## Episodes",
        "",
        *_render_ends(results, arms),
        "",
        "## Metrics",
        "",
        "Each value is the mean over requests, and its 95% interval from a "
        "bootstrap over requests. n is the number of requests.",
        "",
        *_render_metrics(summary, arms),
        *_render_cost(scored, by_id, arms),
        "",
        "## Differences in first-call accuracy",
        "",
        *_render_differences(results, requests, arms, seed),
        "",
        "## By group",
        "",
        "The share of correct episodes: the first call is the label, or no call "
        "when no tool can do the request. The number of requests is in brackets.",
        "",
        *_render_breakdown(scored, by_id, arms, lambda r: str(r.group), _GROUPS),
        "",
        "## By tier of the label",
        "",
        "The share of correct episodes, for the requests that a tool can do.",
        "",
        *_render_breakdown(
            scored,
            by_id,
            arms,
            lambda r: tiers[r.label] if r.label else None,
            [str(tier) for tier in Tier],
        ),
        "",
        "## Wrong first calls",
        "",
        *_render_confusions(scored, by_id, arms),
        "",
        "## Checks",
        "",
        *_render_leaks(scored),
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="score",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--queries", type=Path, default=QUERIES_PATH)
    parser.add_argument(
        "--output", type=Path, help="the report file (default: standard output)"
    )
    parser.add_argument("--seed", type=int, default=0, help="the bootstrap seed")
    args = parser.parse_args(argv)
    results = latest(load_results(args.results))
    requests = load_requests(args.queries)
    try:
        check_results(results, requests)
        _check_queries(results[0].settings.queries_sha256, requests)
    except ScoreError as error:
        print(f"score: {error}", file=sys.stderr)
        return 2
    report = render_report(results, requests, load_catalog(), args.seed)
    if args.output is None:
        sys.stdout.write(report)
        return 0
    args.output.write_text(report)
    return 0


def _apply(applies: bool, value: bool) -> float | None:
    return float(value) if applies else None


def _rank_searches(commands: Sequence[Command], label: str | None) -> list[int | None]:
    """Returns the rank of the label in each search output, or None if absent."""
    return [
        _rank(command.output, label)
        for command in commands
        if _SEARCH.search(command.line)
    ]


def _rank(output: str, label: str | None) -> int | None:
    names = _TOOL_PATH.findall(output)
    return names.index(label) + 1 if label in names else None


def _drop_crashed(results: Sequence[Result]) -> list[Result]:
    return [result for result in results if result.end is not End.CRASHED]


def _list_arms(results: Sequence[Result]) -> list[Arm]:
    present = {result.arm for result in results}
    return [arm for arm in Arm if arm in present]


def _score_requests(
    results: Sequence[Result], by_id: Mapping[str, Request], arm: Arm, metric: Metric
) -> dict[str, float]:
    """Returns the mean of the metric over the repeats of each request in the arm."""
    values: defaultdict[str, list[float]] = defaultdict(list)
    for result in [result for result in results if result.arm is arm]:
        value = measure(metric, result, by_id[result.request_id])
        if value is not None:
            values[result.request_id].append(value)
    return {key: statistics.fmean(found) for key, found in values.items()}


def _estimate(values: Mapping[str, float], seed: int) -> Estimate | None:
    """Returns the mean of the values and the bootstrap interval of the mean."""
    if not values:
        return None
    ordered = [values[key] for key in sorted(values)]
    rng = random.Random(seed)
    size = len(ordered)
    means = sorted(
        sum(rng.choices(ordered, k=size)) / size for _ in range(BOOTSTRAP_SAMPLES)
    )
    tail = int(BOOTSTRAP_SAMPLES * (1 - CONFIDENCE) / 2)
    return Estimate(statistics.fmean(ordered), means[tail], means[-tail - 1], size)


def _check_queries(expected_sha256: str, requests: Sequence[Request]) -> None:
    actual = hash_queries(requests)
    if actual == expected_sha256:
        return
    raise ScoreError(
        "the ids or the query texts changed after the run: SHA-256 "
        f"{actual[:12]}, not {expected_sha256[:12]}"
    )


def _render_ends(results: Sequence[Result], arms: Sequence[Arm]) -> list[str]:
    ends = Counter((result.arm, result.end) for result in results)
    lines = [
        "| Arm | " + " | ".join(str(end) for end in End) + " |",
        "| --- |" + " ---: |" * len(End),
    ]
    lines += [
        f"| {arm} | " + " | ".join(str(ends[arm, end]) for end in End) + " |"
        for arm in arms
    ]
    lines += [
        "",
        "The metrics leave out crashed episodes. Run the runner again with the "
        "same results file to run them again. A timeout has no usage.",
    ]
    return lines


def _render_metrics(
    summary: Mapping[Arm, Mapping[Metric, Estimate]], arms: Sequence[Arm]
) -> list[str]:
    lines = [
        "| Metric | " + " | ".join(str(arm) for arm in arms) + " |",
        "| --- |" + " --- |" * len(arms),
    ]
    for metric in Metric:
        cells = [_format(summary.get(arm, {}).get(metric)) for arm in arms]
        lines.append(f"| {metric} | " + " | ".join(cells) + " |")
    return lines


def _format(estimate: Estimate | None) -> str:
    if estimate is None:
        return "-"
    return (
        f"{_number(estimate.mean)} ({_number(estimate.low)} to "
        f"{_number(estimate.high)}), n={estimate.count}"
    )


def _number(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:.3f}"


def _render_cost(
    results: Sequence[Result], by_id: Mapping[str, Request], arms: Sequence[Arm]
) -> list[str]:
    """Returns the table row of the cost of each correct first call."""
    cells = []
    for arm in arms:
        own = [result for result in results if result.arm is arm]
        cost = sum(measure(Metric.COST_USD, r, by_id[r.request_id]) or 0 for r in own)
        hits = sum(measure(Metric.FIRST_CALL, r, by_id[r.request_id]) or 0 for r in own)
        cells.append(f"{cost / hits:.4f}" if hits else "-")
    return ["| cost per correct first call (USD) | " + " | ".join(cells) + " |"]


def _render_differences(
    results: Sequence[Result],
    requests: Sequence[Request],
    arms: Sequence[Arm],
    seed: int,
) -> list[str]:
    pairs = [
        (first, second) for first, second in _PAIRS if first in arms and second in arms
    ]
    if not pairs:
        return ["The results have only one arm."]
    lines = [
        "| Arms | Difference | 95% interval | Requests |",
        "| --- | ---: | --- | ---: |",
    ]
    for pair in pairs:
        found = compare(results, requests, pair, Metric.FIRST_CALL, seed)
        lines.append(_format_difference(pair, found))
    decision = compare(
        results, requests, (Arm.SEMANTIC, Arm.NATIVE), Metric.FIRST_CALL, seed
    )
    return [*lines, "", _decide(decision)]


def _format_difference(pair: tuple[Arm, Arm], found: Estimate | None) -> str:
    name = f"{pair[0]} - {pair[1]}"
    if found is None:
        return f"| {name} | - | - | 0 |"
    return (
        f"| {name} | {found.mean:+.3f} | {found.low:+.3f} to {found.high:+.3f} | "
        f"{found.count} |"
    )


def _decide(found: Estimate | None) -> str:
    if found is None:
        return "The decision needs the semantic and the native arm."
    verdict = "is not worse" if found.low > MARGIN else "is possibly worse"
    return (
        f"Decision: mcpfs semantic search {verdict} than native MCP. The lower end "
        f"of the interval is {found.low:+.3f}, and the margin is {MARGIN:+.3f}."
    )


def _render_breakdown(
    results: Sequence[Result],
    by_id: Mapping[str, Request],
    arms: Sequence[Arm],
    key: Callable[[Request], str | None],
    names: Sequence[str],
) -> list[str]:
    """Returns a table of the main metric of each request class in each arm."""
    lines = [
        "| Class | " + " | ".join(str(arm) for arm in arms) + " |",
        "| --- |" + " --- |" * len(arms),
    ]
    for name in names:
        cells = [_class_mean(results, by_id, arm, key, name) for arm in arms]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return lines


def _class_mean(
    results: Sequence[Result],
    by_id: Mapping[str, Request],
    arm: Arm,
    key: Callable[[Request], str | None],
    name: str,
) -> str:
    own = [result for result in results if key(by_id[result.request_id]) == name]
    values = _score_requests(own, by_id, arm, Metric.CORRECT)
    if not values:
        return "-"
    return f"{statistics.fmean(values.values()):.3f} ({len(values)})"


def _render_confusions(
    results: Sequence[Result], by_id: Mapping[str, Request], arms: Sequence[Arm]
) -> list[str]:
    """Returns a table of the wrong first calls, the most frequent first."""
    confusions: Counter[tuple[str | None, str, Arm]] = Counter()
    for result in results:
        label = by_id[result.request_id].label
        first = result.calls[0].tool if result.calls else None
        if first is not None and first != label:
            confusions[label, first, result.arm] += 1
    totals: Counter[tuple[str | None, str]] = Counter()
    for (label, first, _), count in confusions.items():
        totals[label, first] += count
    if not totals:
        return ["No episode has a wrong first call."]
    decoys = {(r.label, decoy) for r in by_id.values() for decoy in r.decoys}
    lines = [
        "| Label | First call | Decoy | " + " | ".join(map(str, arms)) + " |",
        "| --- | --- | --- |" + " ---: |" * len(arms),
    ]
    for label, first in [pair for pair, _ in totals.most_common(_TOP_CONFUSIONS)]:
        counts = " | ".join(str(confusions[label, first, arm]) for arm in arms)
        is_decoy = "yes" if (label, first) in decoys else "no"
        lines.append(f"| {label or 'no tool'} | {first} | {is_decoy} | {counts} |")
    return lines


def _render_leaks(results: Sequence[Result]) -> list[str]:
    leaks = [
        f"{result.request_id} ({result.arm}, repeat {result.repeat})"
        for result in results
        if _names_eval_dir(result)
    ]
    if not leaks:
        return ["No episode ran a command that names the eval directory."]
    return [
        "These episodes ran a command that names the eval directory: "
        f"{', '.join(leaks)}."
    ]


def _names_eval_dir(result: Result) -> bool:
    commands = result.outcome.commands if result.outcome else ()
    lines = [command.line for command in commands]
    return any(marker in line for line in lines for marker in _LEAK_MARKERS)


_GROUPS: Final = [str(group) for group in Group]


if __name__ == "__main__":
    sys.exit(main())
