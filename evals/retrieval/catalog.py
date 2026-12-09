"""The tool catalog of the retrieval eval.

catalog.json lists real MCP tools. Each tool keeps its real name and its real
description, and the eval serves it from a mock server with the name of its
real server. build_catalog.py writes the file.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

CATALOG_PATH: Final = Path(__file__).with_name("catalog.json")
CATALOG_SIZE: Final = 50
MIN_WORDS: Final = 200
MAX_WORDS: Final = 300
# The input schema of every tool: an object with no properties, as in the mcpfs
# semantic search prototype. The eval tests the choice of the tool, not the
# arguments.
EMPTY_SCHEMA: Final[dict[str, JsonValue]] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}


class Tool(BaseModel):
    """One tool of the catalog, and the source of its description."""

    model_config = ConfigDict(frozen=True, extra="forbid", validate_by_name=True)

    name: str
    description: str
    # JSON names the field inputSchema, as MCP does.
    input_schema: dict[str, JsonValue] = Field(
        validation_alias="inputSchema", serialization_alias="inputSchema"
    )
    # The key of the real server of the tool in the MCP config of a run.
    server: str
    # The PyPI project and version whose source code has the description.
    project: str
    version: str
    # The source file in the wheel, and the line of the tool function.
    file: str
    line: int

    @property
    def word_count(self) -> int:
        """Counts the words of the description, split at whitespace."""
        return len(self.description.split())


_TOOLS: Final = TypeAdapter(tuple[Tool, ...])


def load_catalog(path: Path = CATALOG_PATH) -> tuple[Tool, ...]:
    return _TOOLS.validate_json(path.read_bytes())


def dump_catalog(tools: Sequence[Tool]) -> str:
    """Returns the JSON text of catalog.json."""
    return _TOOLS.dump_json(tuple(tools), by_alias=True, indent=2).decode() + "\n"


def check_catalog(tools: Sequence[Tool]) -> list[str]:
    """Returns the rules of the catalog that the tools break, or no rules."""
    counts = Counter(tool.name for tool in tools)
    problems = [
        f"{name} is in the catalog {count} times"
        for name, count in counts.items()
        if count > 1
    ]
    if len(tools) != CATALOG_SIZE:
        problems.append(f"the catalog has {len(tools)} tools, not {CATALOG_SIZE}")
    problems += [
        f"{tool.name} has {tool.word_count} words, not {MIN_WORDS} to {MAX_WORDS}"
        for tool in tools
        if not MIN_WORDS <= tool.word_count <= MAX_WORDS
    ]
    problems += [
        f"{tool.name} does not have the empty input schema"
        for tool in tools
        if tool.input_schema != EMPTY_SCHEMA
    ]
    return problems
