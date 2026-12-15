"""The tool catalog of the retrieval eval follows its rules, and the builder
reproduces it from the pinned PyPI wheels."""

from __future__ import annotations

import filecmp
import json
import urllib.request
from pathlib import Path
from typing import Final

import pytest

from evals.retrieval import build_catalog
from evals.retrieval.catalog import CATALOG_PATH, check_catalog, load_catalog

_EVAL_DIR: Final = CATALOG_PATH.parent
_PYPI: Final = "https://pypi.org/simple/"


def test_catalog_rules() -> None:
    assert check_catalog(load_catalog()) == []


def test_catalog_matches_selection() -> None:
    selection = json.loads((_EVAL_DIR / "selection.json").read_text())
    expected = [
        (server, source["project"], source["version"], name, file)
        for server, source in selection["servers"].items()
        for name, file in source["tools"].items()
    ]

    actual = [
        (tool.server, tool.project, tool.version, tool.name, tool.file)
        for tool in load_catalog()
    ]

    assert actual == expected


@pytest.mark.parametrize(
    ("code", "description"),
    [
        ('@mcp.tool\ndef add():\n    """Adds."""\n', "Adds."),
        ('@mcp.tool()\nasync def add():\n    """Adds."""\n', "Adds."),
        (
            '@server.tool(name="add", description="Adds two numbers.")\n'
            'def plus():\n    """Not the description."""\n',
            "Adds two numbers.",
        ),
        (
            "class Handler:\n"
            "    def __init__(self, mcp):\n"
            '        mcp.tool(name="add")(self.add_numbers)\n'
            "    def add_numbers(self):\n"
            '        """Adds.\n\n        Keeps the indentation.\n        """\n',
            "Adds.\n\n        Keeps the indentation.\n        ",
        ),
    ],
    ids=["decorator", "decorator-call", "description-argument", "registration-call"],
)
def test_find_description(code: str, description: str) -> None:
    found = build_catalog.find_description(code.encode(), "server.py", "add")

    assert found.text == description


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("def add():\n    pass\n", "registers the tool add 0 times"),
        (
            '@mcp.tool\ndef add():\n    """A."""\n@mcp.tool(name="add")\ndef b():\n'
            '    """B."""\n',
            "registers the tool add 2 times",
        ),
        ("@mcp.tool\ndef add():\n    pass\n", "has no string description"),
        (
            '@mcp.tool(description=TEXT)\ndef add():\n    """A."""\n',
            "has no string description",
        ),
    ],
    ids=["no-registration", "two-registrations", "no-docstring", "description-name"],
)
def test_find_description_refuses(code: str, error: str) -> None:
    with pytest.raises(build_catalog.BuildError, match=error):
        build_catalog.find_description(code.encode(), "server.py", "add")


@pytest.mark.network
def test_build_reproduces_files(tmp_path: Path) -> None:
    """A build from the pinned wheels writes the files that the repository has."""
    try:
        urllib.request.urlopen(_PYPI, timeout=10).close()
    except OSError as error:
        pytest.skip(f"PyPI is not reachable: {error}")
    output = tmp_path / "output"

    status = build_catalog.main(
        ["--output", str(output), "--wheels", str(tmp_path / "wheels")]
    )

    assert status == 0
    for name in ["catalog.json", "SOURCES.md"]:
        assert (output / name).read_bytes() == (_EVAL_DIR / name).read_bytes(), name
    comparison = filecmp.dircmp(output / "licenses", _EVAL_DIR / "licenses")
    assert _list_differences(comparison) == []


def _list_differences(comparison: filecmp.dircmp[str]) -> list[str]:
    differences = [
        *comparison.left_only,
        *comparison.right_only,
        *comparison.diff_files,
    ]
    for child in comparison.subdirs.values():
        differences += _list_differences(child)
    return differences
