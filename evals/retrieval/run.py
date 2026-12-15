"""Runs the episodes of the retrieval eval, and writes one result line for each.

    uv run python -m evals.retrieval.run --results results.jsonl [options]

An episode runs one request in one arm through `lattice-agent run`, with a new
workspace, new mock servers (one for each catalog server), a new call log, and
in the mcpfs arms a new mount. The arms are:

  native    The agent connects to the mock servers as an MCP client.
  literal   mcpfs mounts the mock servers, and the mount hint names the literal
            search.
  semantic  The same mount, and the hint names the semantic search. Set
            MCPFS_SEMANTIC_MODEL, and MCPFS_SEMANTIC_PYTHON if python3 does not
            have the packages of the mcpfs semantic search.

lattice-agent gets the environment of the runner, so set LLM_MODEL and the
other LLM settings. The mcpfs arms need mcpfs-fusefs on PATH.

The runner keeps the arms of a request together, in a seeded random order, so
that a change at the LLM provider during the run affects all the arms. It runs
--workers episodes at the same time, and it adds each result to --results when
the episode ends. When it starts again with the same file, it runs only the
episodes that have no result, or whose last result is a crash. It starts no new
episode after the cost of the results passes --max-cost-usd, so the cost can
pass the cap by the cost of the episodes that are running.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import IO, Final, assert_never

from pydantic import BaseModel, ConfigDict, JsonValue

from evals.retrieval.catalog import CATALOG_PATH, load_catalog
from evals.retrieval.queries import QUERIES_PATH, Request, hash_queries, load_requests
from lattice_agent.mcp_config import StdioServer
from lattice_agent.mcpfs import SearchMode

# The line after each request. It is the same in all the arms.
TASK_LINE: Final = (
    "Use the MCP tools to do this. If a detail is missing, assume a plausible "
    "value. If no tool can do it, say so and stop."
)
CLI: Final = Path(sys.executable).parent / "lattice-agent"
MOCK_SERVER: Final = Path(__file__).with_name("mock_server.py")
DEFAULT_MAX_STEPS: Final = 15
DEFAULT_TIMEOUT_S: Final = 300.0
DEFAULT_WORKERS: Final = 8
_FUSEFS: Final = "mcpfs-fusefs"
_SEMANTIC_MODEL: Final = "MCPFS_SEMANTIC_MODEL"
_REPO: Final = Path(__file__).resolve().parents[2]
# The time that lattice-agent gets to unmount after SIGTERM.
_STOP_TIMEOUT_S: Final = 30.0
# The characters of stderr that a result keeps after a timeout or a crash.
_STDERR_TAIL: Final = 4000


class RunError(RuntimeError):
    """The runner cannot start, or cannot go on."""


class Arm(StrEnum):
    """How the agent reaches the mock servers."""

    NATIVE = "native"
    LITERAL = "literal"
    SEMANTIC = "semantic"

    def cli_options(self, mountpoint: Path) -> list[str]:
        """Returns the options of `lattice-agent run` for the arm."""
        match self:
            case Arm.NATIVE:
                return ["--mcp-mode", "native"]
            case Arm.LITERAL:
                return _mount_options(mountpoint, SearchMode.LITERAL)
            case Arm.SEMANTIC:
                return _mount_options(mountpoint, SearchMode.SEMANTIC)
            case _:
                assert_never(self)


class End(StrEnum):
    """How an episode ended."""

    # The agent finished.
    FINISHED = "finished"
    # The agent stopped before it finished, for example at the step limit.
    STOPPED = "stopped"
    # The runner stopped lattice-agent at the time limit. The result has no
    # outcome, because lattice-agent prints it only when the run ends.
    TIMEOUT = "timeout"
    # lattice-agent printed no outcome. The episode runs again on a resume.
    CRASHED = "crashed"


class Call(BaseModel):
    """A line of the call log of the mock servers."""

    model_config = ConfigDict(frozen=True)

    time: datetime
    server: str
    tool: str
    arguments: dict[str, JsonValue]


class Usage(BaseModel):
    """The usage in the outcome of `lattice-agent run`."""

    model_config = ConfigDict(frozen=True)

    llm_calls: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    cost_usd: float


class Command(BaseModel):
    """A terminal command in the outcome of `lattice-agent run`."""

    model_config = ConfigDict(frozen=True)

    line: str
    output: str


class Outcome(BaseModel):
    """The JSON that `lattice-agent run` prints when the run ends."""

    model_config = ConfigDict(frozen=True)

    conversation_id: str
    status: str
    answer: str
    usage: Usage
    commands: tuple[Command, ...]


class Settings(BaseModel):
    """What all the episodes of a results file share."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    max_steps: int
    timeout_s: float
    task_line: str
    catalog_sha256: str
    # hash_queries of all the requests: a label fix keeps the results valid.
    queries_sha256: str
    # git describe of lattice-agent, with -dirty for changes that are not
    # committed.
    harness_commit: str
    # The SHA-256 of mcpfs-fusefs, or None when it is not on PATH.
    mcpfs_sha256: str | None


class Result(BaseModel):
    """One line of the results file: what one episode did."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str
    arm: Arm
    repeat: int
    end: End
    # None after a timeout.
    exit_code: int | None
    wall_s: float
    # The tool calls that the mock servers logged, in order.
    calls: tuple[Call, ...]
    # None after a timeout or a crash.
    outcome: Outcome | None
    # The end of stderr after a timeout or a crash, else empty.
    stderr_tail: str
    settings: Settings

    @property
    def key(self) -> tuple[str, Arm, int]:
        return (self.request_id, self.arm, self.repeat)


@dataclass(frozen=True)
class Episode:
    """One run of a request in an arm."""

    request: Request
    arm: Arm
    repeat: int

    @property
    def key(self) -> tuple[str, Arm, int]:
        return (self.request.id, self.arm, self.repeat)


def plan_episodes(
    requests: Sequence[Request], arms: Sequence[Arm], repeats: int, seed: int
) -> list[Episode]:
    """Returns the episodes in a seeded random order.

    The arms of a request and repeat stay next to each other, in a random order.
    """
    rng = random.Random(seed)
    blocks = [(request, repeat) for request in requests for repeat in range(repeats)]
    rng.shuffle(blocks)
    episodes: list[Episode] = []
    for request, repeat in blocks:
        order = list(arms)
        rng.shuffle(order)
        episodes += [Episode(request, arm, repeat) for arm in order]
    return episodes


def sample_requests(
    requests: Sequence[Request], size: int | None, seed: int
) -> list[Request]:
    """Returns size requests chosen at random with the seed, or all requests."""
    if size is None or size >= len(requests):
        return list(requests)
    return random.Random(seed).sample(list(requests), size)


def read_settings(
    env: Mapping[str, str],
    max_steps: int,
    timeout_s: float,
    requests: Sequence[Request],
) -> Settings:
    """Returns the settings of a run, with the hashes of its inputs."""
    model = env.get("LLM_MODEL")
    if not model:
        raise RunError("set LLM_MODEL to the LiteLLM model name of the agent")
    fusefs = shutil.which(_FUSEFS, path=env.get("PATH"))
    return Settings(
        model=model,
        max_steps=max_steps,
        timeout_s=timeout_s,
        task_line=TASK_LINE,
        catalog_sha256=_hash_file(CATALOG_PATH),
        queries_sha256=hash_queries(requests),
        harness_commit=_describe_commit(),
        mcpfs_sha256=_hash_file(Path(fusefs)) if fusefs else None,
    )


def check_arms(arms: Sequence[Arm], settings: Settings, env: Mapping[str, str]) -> None:
    """Raises RunError when an arm cannot run in this environment."""
    needs_mount = any(arm is not Arm.NATIVE for arm in arms)
    if needs_mount and settings.mcpfs_sha256 is None:
        raise RunError(f"the mcpfs arms need {_FUSEFS} on PATH")
    if Arm.SEMANTIC in arms and not env.get(_SEMANTIC_MODEL):
        raise RunError(f"the semantic arm needs {_SEMANTIC_MODEL}")


def load_results(path: Path) -> list[Result]:
    """Returns the results of a results file, or no results if there is none."""
    if not path.exists():
        return []
    lines = path.read_text().splitlines()
    return [Result.model_validate_json(line) for line in lines if line]


def run_episode(episode: Episode, settings: Settings, env: Mapping[str, str]) -> Result:
    """Runs one episode in a new temporary directory, and returns its result."""
    with tempfile.TemporaryDirectory(
        prefix="retrieval-", ignore_cleanup_errors=True
    ) as temp:
        directory = Path(temp)
        workspace = directory / "workspace"
        workspace.mkdir()
        call_log = directory / "calls.jsonl"
        call_log.touch()
        config = _write_config(directory / "mcp.json", call_log)
        command = [
            str(CLI),
            "run",
            f"{episode.request.query}\n\n{settings.task_line}",
            *["--workspace", str(workspace), "--mcp-config", str(config)],
            *["--max-steps", str(settings.max_steps)],
            *episode.arm.cli_options(directory / "mcp"),
        ]
        started = time.monotonic()
        with (directory / "stderr.txt").open("w+") as stderr:
            exit_code, stdout = _run_cli(command, env, stderr, settings.timeout_s)
            stderr.seek(0)
            errors = stderr.read()
        wall_s = time.monotonic() - started
        outcome = _read_outcome(stdout)
        return Result(
            request_id=episode.request.id,
            arm=episode.arm,
            repeat=episode.repeat,
            end=_find_end(exit_code, outcome),
            exit_code=exit_code,
            wall_s=round(wall_s, 3),
            calls=_read_calls(call_log),
            outcome=outcome,
            stderr_tail="" if outcome else errors[-_STDERR_TAIL:],
            settings=settings,
        )


def run_all(
    episodes: Sequence[Episode],
    run_one: Callable[[Episode], Result],
    save: Callable[[Result], None],
    workers: int,
    budget: Budget,
) -> None:
    """Runs the episodes, workers at a time, until all ran or the budget is spent.

    save gets each result in the order the episodes end.
    """
    queue = iter(episodes)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        running: set[Future[Result]] = set()
        while True:
            running |= _submit(pool, queue, run_one, workers - len(running), budget)
            if not running:
                return
            ended, running = wait(running, return_when=FIRST_COMPLETED)
            for future in ended:
                result = future.result()
                save(result)
                budget.add(result)


class Budget:
    """The cost cap of a run, and the cost of its results."""

    def __init__(self, cap_usd: float | None, results: Sequence[Result]) -> None:
        self.cap_usd = cap_usd
        self.spent_usd = 0.0
        # Why the cap cannot work, if it cannot.
        self.problem: str | None = None
        for result in results:
            self.add(result)

    @property
    def is_spent(self) -> bool:
        if self.cap_usd is None:
            return False
        return self.problem is not None or self.spent_usd >= self.cap_usd

    def add(self, result: Result) -> None:
        usage = result.outcome.usage if result.outcome else None
        if usage is None:
            return
        self.spent_usd += usage.cost_usd
        if self.cap_usd is None:
            return
        has_no_price = usage.llm_calls > 0 and usage.cost_usd == 0
        if has_no_price:
            self.problem = (
                f"LiteLLM has no price for {result.settings.model}, so the cost "
                "cap cannot work"
            )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    env = dict(os.environ)
    arms = list(dict.fromkeys(Arm(arm) for arm in args.arms))
    requests = load_requests(args.queries)
    try:
        settings = read_settings(env, args.max_steps, args.timeout_s, requests)
        check_arms(arms, settings, env)
        results = load_results(args.results)
        _check_settings(results, settings)
    except RunError as error:
        print(f"run: {error}", file=sys.stderr)
        return 2
    sampled_requests = sample_requests(requests, args.sample, args.seed)
    episodes = plan_episodes(sampled_requests, arms, args.repeats, args.seed)
    done = {result.key for result in results if result.end is not End.CRASHED}
    todo = [episode for episode in episodes if episode.key not in done]
    budget = Budget(args.max_cost_usd, results)
    print(f"run: {len(todo)} of {len(episodes)} episodes to run", file=sys.stderr)
    run_one = partial(run_episode, settings=settings, env=env)
    args.results.parent.mkdir(parents=True, exist_ok=True)
    with args.results.open("a") as output:
        run_all(todo, run_one, partial(_save, output), args.workers, budget)
    return _report_end(load_results(args.results), episodes, budget)


def _mount_options(mountpoint: Path, search: SearchMode) -> list[str]:
    return [
        *["--mcp-mode", "mcpfs", "--mcp-search", search.value],
        *["--mcp-mount", str(mountpoint)],
    ]


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _describe_commit() -> str:
    describe = subprocess.run(
        ["git", "describe", "--always", "--dirty", "--abbrev=12"],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    return describe.stdout.strip() or "unknown"


def _check_settings(results: Sequence[Result], settings: Settings) -> None:
    other = next((r.settings for r in results if r.settings != settings), None)
    if other is None:
        return
    raise RunError(
        "the results file has episodes with other settings, so use a new file. "
        f"Now: {settings.model_dump_json()}. In the file: {other.model_dump_json()}"
    )


def _write_config(path: Path, call_log: Path) -> Path:
    """Writes the MCP config that starts one mock server for each catalog server."""
    servers = dict.fromkeys(tool.server for tool in load_catalog())
    entries = {
        server: StdioServer(
            command=sys.executable,
            args=(
                *(str(MOCK_SERVER), "--catalog", str(CATALOG_PATH)),
                *("--catalog-server", server, "--call-log", str(call_log)),
            ),
        ).model_dump(mode="json", exclude_none=True)
        for server in servers
    }
    path.write_text(json.dumps({"mcpServers": entries}))
    return path


def _run_cli(
    command: list[str], env: Mapping[str, str], stderr: IO[str], timeout_s: float
) -> tuple[int | None, str]:
    """Runs lattice-agent, and returns its exit code and stdout.

    The exit code is None when lattice-agent passed the time limit.
    """
    process = subprocess.Popen(
        command,
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=stderr,
        text=True,
    )
    try:
        stdout, _ = process.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _stop(process)
        return None, ""
    return process.returncode, stdout


def _stop(process: subprocess.Popen[str]) -> None:
    """Stops lattice-agent as Ctrl-C does, so that it unmounts, else kills it."""
    process.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.communicate(timeout=_STOP_TIMEOUT_S)
        return
    process.kill()
    process.wait()


def _read_outcome(stdout: str) -> Outcome | None:
    """Returns the outcome on the last line of stdout, if there is one."""
    lines = stdout.strip().splitlines()
    if not lines:
        return None
    with contextlib.suppress(ValueError):
        return Outcome.model_validate_json(lines[-1])
    return None


def _find_end(exit_code: int | None, outcome: Outcome | None) -> End:
    if exit_code is None:
        return End.TIMEOUT
    if outcome is None:
        return End.CRASHED
    return End.FINISHED if exit_code == 0 else End.STOPPED


def _read_calls(call_log: Path) -> tuple[Call, ...]:
    lines = call_log.read_text().splitlines()
    return tuple(Call.model_validate_json(line) for line in lines if line)


def _save(output: IO[str], result: Result) -> None:
    """Adds the result to the results file, and logs the episode end."""
    output.write(result.model_dump_json() + "\n")
    output.flush()
    print(f"run: {result.request_id} {result.arm} {result.end}", file=sys.stderr)


def _submit(
    pool: ThreadPoolExecutor,
    queue: Iterator[Episode],
    run_one: Callable[[Episode], Result],
    slots: int,
    budget: Budget,
) -> set[Future[Result]]:
    """Starts up to slots episodes from the queue, while the budget lasts."""
    futures: set[Future[Result]] = set()
    while len(futures) < slots and not budget.is_spent:
        episode = next(queue, None)
        if episode is None:
            break
        futures.add(pool.submit(run_one, episode))
    return futures


def _report_end(
    results: Sequence[Result], episodes: Sequence[Episode], budget: Budget
) -> int:
    """Prints how the run ended, and returns 0 if every episode has a result."""
    last = {result.key: result for result in results}
    missing = [e for e in episodes if e.key not in last]
    crashed = [e for e in episodes if e.key in last and last[e.key].end is End.CRASHED]
    print(
        f"run: {len(episodes) - len(missing) - len(crashed)} of {len(episodes)} "
        f"episodes have a result, {len(crashed)} crashed, and the results cost "
        f"${budget.spent_usd:.2f}",
        file=sys.stderr,
    )
    if budget.problem:
        print(f"run: {budget.problem}", file=sys.stderr)
    is_complete = not missing and not crashed
    return 0 if is_complete else 1


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--results", type=Path, required=True, help="the JSON Lines results file"
    )
    parser.add_argument(
        "--arms",
        nargs="+",
        choices=list(Arm),
        default=list(Arm),
        help="the arms to run (default: all)",
    )
    parser.add_argument(
        "--sample",
        type=int,
        help="run this number of requests, chosen at random with --seed "
        "(default: all the requests)",
    )
    parser.add_argument(
        "--repeats", type=int, default=1, help="runs of each request in each arm"
    )
    parser.add_argument(
        "--seed", type=int, default=0, help="the seed of the sample and the order"
    )
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument(
        "--max-steps",
        type=int,
        default=DEFAULT_MAX_STEPS,
        help="the most LLM calls of an episode",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help="the most wall time of an episode",
    )
    parser.add_argument(
        "--max-cost-usd",
        type=float,
        help="start no new episode after the results cost this much",
    )
    parser.add_argument("--queries", type=Path, default=QUERIES_PATH)
    args = parser.parse_args(argv)
    counts = [args.repeats, args.workers, args.max_steps, args.sample or 1]
    if min(counts) < 1:
        parser.error("--sample, --repeats, --workers, and --max-steps need 1 or more")
    return args


if __name__ == "__main__":
    sys.exit(main())
