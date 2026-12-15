"""The requests of the retrieval eval, and their labels.

queries.json keeps the format of the mcpfs semantic search prototype, so that
examples/semantic-search/evaluate.py can read it. Each request has an id, a
group, the query text, a label (JSON names it expected), and decoys. The label
is the one catalog tool that can do the request, or null when no catalog tool
can do it. The decoys are the tools that are easy to confuse with the label,
or the tools nearest to a request that no tool can do. JSON gives each tool as
its path in the mounted catalog, tools/NAME. load_requests keeps the names.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, assert_never

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter

from evals.retrieval.catalog import Tool
from evals.retrieval.similarity import STOP_WORDS, tokenize, tool_words

QUERIES_PATH: Final = Path(__file__).with_name("queries.json")
# The fewest requests that each catalog tool is the label of.
MIN_LABELS: Final = 2
_TOOL_DIR: Final = "tools/"


class Group(StrEnum):
    """How a request relates to the catalog and to its label."""

    # A phrase of the label description.
    VERBATIM = "verbatim"
    # A paraphrase that shares some words with the label.
    CLOSE = "close"
    # Describes the need, not the operation.
    INDIRECT = "indirect"
    # Shares no content word with the label name and description.
    ZERO_OVERLAP = "zero_overlap"
    # Outside every domain of the catalog.
    UNRELATED = "unrelated"
    # A near miss: a sibling of a catalog tool would do it, but no catalog tool.
    OUT_OF_CATALOG = "out_of_catalog"

    @property
    def is_answerable(self) -> bool:
        """Tells if a catalog tool can do the requests of the group."""
        match self:
            case Group.VERBATIM | Group.CLOSE | Group.INDIRECT | Group.ZERO_OVERLAP:
                return True
            case Group.UNRELATED | Group.OUT_OF_CATALOG:
                return False
            case _:
                assert_never(self)


# The number of requests in each group.
GROUP_SIZES: Final[Mapping[Group, int]] = {
    Group.VERBATIM: 10,
    Group.CLOSE: 38,
    Group.INDIRECT: 32,
    Group.ZERO_OVERLAP: 22,
    Group.UNRELATED: 15,
    Group.OUT_OF_CATALOG: 15,
}


def _read_path(path: str) -> str:
    name = path.removeprefix(_TOOL_DIR)
    if name == path:
        raise ValueError(f"expected a tool path that starts with {_TOOL_DIR}")
    return name


# A tool path in JSON, and the tool name after validation.
_ToolName = Annotated[str, AfterValidator(_read_path)]


class Request(BaseModel):
    """One request of the eval, and its label."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    group: Group
    label: _ToolName | None = Field(validation_alias="expected")
    decoys: tuple[_ToolName, ...]
    query: str
    # The query shares no word at all with its label, stop words too.
    strict_zero: bool = False


_REQUESTS: Final = TypeAdapter(tuple[Request, ...])


def load_requests(path: Path = QUERIES_PATH) -> tuple[Request, ...]:
    return _REQUESTS.validate_json(path.read_bytes())


def hash_queries(requests: Sequence[Request]) -> str:
    """Returns the SHA-256 of the id and the query text of each request, in order.

    An episode depends on these, and on nothing else in queries.json. The
    labels, decoys, and groups change only the score, so a fix to them keeps
    the results valid.
    """
    queries = [(request.id, request.query) for request in requests]
    return hashlib.sha256(json.dumps(queries, ensure_ascii=False).encode()).hexdigest()


def check_requests(requests: Sequence[Request], tools: Sequence[Tool]) -> list[str]:
    """Returns the rules of the suite that the requests break, or no rules."""
    catalog = {tool.name: tool for tool in tools}
    ids = Counter(request.id for request in requests)
    problems = [f"the id {id_} is in {n} requests" for id_, n in ids.items() if n > 1]
    groups = Counter(request.group for request in requests)
    problems += [
        f"the group {group} has the wrong number of requests: {groups[group]}, "
        f"not {size}"
        for group, size in GROUP_SIZES.items()
        if groups[group] != size
    ]
    labels = Counter(request.label for request in requests)
    problems += [
        f"{name} is the label of too few requests: {labels[name]}, "
        f"not {MIN_LABELS} or more"
        for name in catalog
        if labels[name] < MIN_LABELS
    ]
    for request in requests:
        problems += _check_request(request, catalog)
    return problems


def _check_request(request: Request, catalog: Mapping[str, Tool]) -> list[str]:
    names = [request.label, *request.decoys] if request.label else request.decoys
    problems = [
        f"{request.id}: {name} is not in the catalog"
        for name in names
        if name not in catalog
    ]
    if request.label in request.decoys:
        problems.append(f"{request.id}: the label is also a decoy")
    if (request.label is not None) != request.group.is_answerable:
        problems.append(
            f"{request.id}: the label {request.label} does not agree with "
            f"the group {request.group}"
        )
    label = catalog.get(request.label) if request.label else None
    if label is None:
        return problems
    return problems + _check_wording(request, label)


def _check_wording(request: Request, label: Tool) -> list[str]:
    match request.group:
        case Group.VERBATIM:
            return _check_phrase(request, label)
        case Group.ZERO_OVERLAP:
            return _check_overlap(request, label)
        case Group.CLOSE | Group.INDIRECT | Group.UNRELATED | Group.OUT_OF_CATALOG:
            return []
        case _:
            assert_never(request.group)


def _check_phrase(request: Request, label: Tool) -> list[str]:
    if request.query.casefold() in label.description.casefold():
        return []
    return [f"{request.id}: the query is not in the {label.name} description"]


def _check_overlap(request: Request, label: Tool) -> list[str]:
    ignored = frozenset() if request.strict_zero else STOP_WORDS
    shared = set(tokenize(request.query)) & set(tool_words(label)) - ignored
    if not shared:
        return []
    words = ", ".join(sorted(shared))
    return [f"{request.id}: the query shares words with {label.name}: {words}"]
