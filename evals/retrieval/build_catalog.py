"""Builds the tool catalog of the retrieval eval from pinned PyPI wheels.

    uv run python -m evals.retrieval.build_catalog [--wheels DIR]

selection.json names each server of the catalog, its PyPI project, version, and
wheel SHA-256, and the tools to take from it. The builder downloads each wheel
from PyPI, or reads it from --wheels, and checks its SHA-256. It reads each
description from the Python source with ast: the description argument of the
tool registration if there is one, else the docstring of the tool function as
the source has it. No server code runs.

The builder writes catalog.json, SOURCES.md, and the license files of the
wheels in licenses/.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import json
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from evals.retrieval.catalog import (
    EMPTY_SCHEMA,
    Tool,
    check_catalog,
    dump_catalog,
)

_HERE: Final = Path(__file__).parent
_PYPI_URL: Final = "https://pypi.org/pypi/{project}/{version}/json"
_DOWNLOAD_TIMEOUT_S: Final = 60
_LICENSE_DIR: Final = ".dist-info/licenses/"
# The registration method of FastMCP and of the MCPServer of the MCP SDK.
_REGISTER: Final = "tool"


class BuildError(RuntimeError):
    """The builder cannot make a catalog from the selection."""


class _Source(BaseModel):
    """A server of the catalog, and the wheel that has its source code."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    project: str
    version: str
    sha256: str
    license: str
    # Each tool name, and the file in the wheel that registers the tool.
    tools: dict[str, str]


class _Selection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    servers: dict[str, _Source]


@dataclass(frozen=True)
class Description:
    """The description of a tool, and the line of the tool function."""

    text: str
    line: int


@dataclass(frozen=True)
class _LicenseFile:
    project: str
    # The path of the file, relative to the output directory.
    path: str


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        selection = _Selection.model_validate_json(args.selection.read_bytes())
        _build(selection, args.output, args.wheels)
    except BuildError as error:
        print(f"build_catalog: {error}", file=sys.stderr)
        return 1
    return 0


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="build_catalog", description=__doc__)
    parser.add_argument(
        "--selection",
        type=Path,
        default=_HERE / "selection.json",
        help="the servers and tools of the catalog (default: selection.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=_HERE,
        help="directory for catalog.json, SOURCES.md, and licenses/ "
        "(default: the directory of this script)",
    )
    parser.add_argument(
        "--wheels",
        type=Path,
        help="directory that keeps the downloaded wheels for the next build "
        "(default: a temporary directory)",
    )
    return parser.parse_args(argv)


def _build(selection: _Selection, output: Path, wheels: Path | None) -> None:
    tools: list[Tool] = []
    licenses: list[_LicenseFile] = []
    license_dir = output / "licenses"
    shutil.rmtree(license_dir, ignore_errors=True)
    license_dir.mkdir(parents=True)
    with _open_wheel_dir(wheels) as wheel_dir:
        for server, source in selection.servers.items():
            wheel = _fetch_wheel(source, wheel_dir)
            tools += _read_tools(wheel, server, source)
            licenses += _copy_licenses(wheel, source.project, output)
    problems = check_catalog(tools)
    if problems:
        raise BuildError("; ".join(problems))
    (output / "catalog.json").write_text(dump_catalog(tools))
    (output / "SOURCES.md").write_text(_render_sources(selection, tools, licenses))


@contextlib.contextmanager
def _open_wheel_dir(wheels: Path | None) -> Iterator[Path]:
    if wheels is not None:
        wheels.mkdir(parents=True, exist_ok=True)
        yield wheels
        return
    with tempfile.TemporaryDirectory(prefix="retrieval-wheels-") as temp_dir:
        yield Path(temp_dir)


def _fetch_wheel(source: _Source, wheel_dir: Path) -> Path:
    """Returns the wheel of source, and downloads it if wheel_dir does not have it."""
    wheel = wheel_dir / f"{source.project}-{source.version}.whl"
    if wheel.exists() and _hash_file(wheel) == source.sha256:
        return wheel
    content = _download(_find_wheel_url(source))
    digest = hashlib.sha256(content).hexdigest()
    if digest != source.sha256:
        raise BuildError(
            f"the wheel of {source.project} {source.version} has SHA-256 {digest}, "
            f"not {source.sha256}"
        )
    wheel.write_bytes(content)
    return wheel


def _find_wheel_url(source: _Source) -> str:
    """Returns the PyPI URL of the wheel of source that has the pinned SHA-256."""
    url = _PYPI_URL.format(project=source.project, version=source.version)
    release = json.loads(_download(url))
    urls = [
        file["url"]
        for file in release["urls"]
        if file["digests"]["sha256"] == source.sha256
    ]
    if not urls:
        raise BuildError(
            f"PyPI has no file of {source.project} {source.version} with SHA-256 "
            f"{source.sha256}"
        )
    return urls[0]


def _download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_S) as response:
            return response.read()
    except OSError as error:
        raise BuildError(f"cannot download {url}: {error}") from error


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_description(code: bytes, file: str, name: str) -> Description:
    """Finds the registration of the tool name in Python code, and its description.

    The description is the description argument of the registration, else the
    docstring of the tool function as the code has it.

    Raises:
        BuildError: The code does not register the tool exactly once, or the
            tool has no description.
    """
    tree = ast.parse(code, filename=file)
    matches = [
        (call, function)
        for call, function in _list_registrations(tree)
        if _read_name(call, function) == name
    ]
    if len(matches) != 1:
        raise BuildError(f"{file} registers the tool {name} {len(matches)} times")
    call, function = matches[0]
    return Description(_read_description(call, function, file), function.lineno)


def _read_tools(wheel: Path, server: str, source: _Source) -> list[Tool]:
    tools: list[Tool] = []
    with zipfile.ZipFile(wheel) as archive:
        for name, file in source.tools.items():
            description = find_description(archive.read(file), file, name)
            tool = Tool(
                name=name,
                description=description.text,
                input_schema=EMPTY_SCHEMA,
                server=server,
                project=source.project,
                version=source.version,
                file=file,
                line=description.line,
            )
            tools.append(tool)
    return tools


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Registration = tuple[ast.Call | None, _Function]


def _list_registrations(tree: ast.Module) -> Iterator[_Registration]:
    """Yields each tool registration of a module, and the function it registers.

    The forms are a decorator, @server.tool or @server.tool(...), and a call,
    server.tool(...)(function). The call of a decorator without arguments is
    None.
    """
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    for function in functions:
        for decorator in function.decorator_list:
            yield from _read_decorator(decorator, function)
    for node in ast.walk(tree):
        yield from _read_call(node, functions)


def _read_decorator(decorator: ast.expr, function: _Function) -> list[_Registration]:
    call = decorator if isinstance(decorator, ast.Call) else None
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return [(call, function)] if _is_register(target) else []


def _read_call(node: ast.AST, functions: list[_Function]) -> list[_Registration]:
    """Reads server.tool(...)(function), where function names one function of the
    module, also as self.function."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Call):
        return []
    register = node.func
    is_registration = _is_register(register.func) and len(node.args) == 1
    if not is_registration:
        return []
    target = _read_identifier(node.args[0])
    matches = [function for function in functions if function.name == target]
    return [(register, matches[0])] if len(matches) == 1 else []


def _is_register(node: ast.expr) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == _REGISTER


def _read_identifier(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _read_name(call: ast.Call | None, function: _Function) -> str | None:
    """Returns the tool name: the name argument, else the function name.

    The name is None when the name argument is not a string literal.
    """
    argument = _find_argument(call, "name")
    return function.name if argument is None else _read_literal(argument)


def _read_description(call: ast.Call | None, function: _Function, file: str) -> str:
    """Returns the description argument, else the docstring as the source has it."""
    argument = _find_argument(call, "description")
    description = (
        ast.get_docstring(function, clean=False)
        if argument is None
        else _read_literal(argument)
    )
    if not description:
        raise BuildError(f"{file}:{function.lineno} has no string description")
    return description


def _find_argument(call: ast.Call | None, key: str) -> ast.expr | None:
    keywords = [] if call is None else call.keywords
    values = [keyword.value for keyword in keywords if keyword.arg == key]
    return values[0] if values else None


def _read_literal(node: ast.expr) -> str | None:
    """Returns the text of a string literal, or None for another expression."""
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return None
    return node.value


def _copy_licenses(wheel: Path, project: str, output: Path) -> list[_LicenseFile]:
    """Copies the license files of a wheel to output/licenses/PROJECT/."""
    copied: list[_LicenseFile] = []
    with zipfile.ZipFile(wheel) as archive:
        members = [name for name in archive.namelist() if _LICENSE_DIR in name]
        for member in sorted(members):
            path = Path("licenses", project, member.rsplit("/", 1)[1])
            (output / path).parent.mkdir(parents=True, exist_ok=True)
            (output / path).write_bytes(archive.read(member))
            copied.append(_LicenseFile(project, path.as_posix()))
    return copied


def _render_sources(
    selection: _Selection, tools: Sequence[Tool], licenses: Sequence[_LicenseFile]
) -> str:
    lines = [
        "# Sources of the tool descriptions",
        "",
        "build_catalog.py writes this file from selection.json. Do not edit it.",
        "",
        f"[catalog.json](catalog.json) has {len(tools)} tools from "
        f"{len(selection.servers)} MCP server packages on PyPI. Each tool keeps its "
        "name and its description as the source code of the package has them: the "
        "`description` argument of the tool registration if there is one, else the "
        "docstring of the tool function with its indentation "
        "(`ast.get_docstring(node, clean=False)`). No server code ran. Every tool "
        "has the input schema `" + json.dumps(EMPTY_SCHEMA) + "`.",
        "",
        "## Tools",
        "",
        "| Tool | Server | Words | Source file and line of the tool function |",
        "| --- | --- | ---: | --- |",
    ]
    lines += [
        f"| `{tool.name}` | {tool.server} | {tool.word_count} | "
        f"{tool.project} {tool.version}: `{tool.file}` line {tool.line} |"
        for tool in tools
    ]
    lines += [
        "",
        "## Packages and licenses",
        "",
        "| Server | PyPI project | Version | Wheel SHA-256 | License | License files |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for server, source in selection.servers.items():
        files = [item.path for item in licenses if item.project == source.project]
        links = ", ".join(f"[{Path(path).name}]({path})" for path in files)
        lines.append(
            f"| {server} | [{source.project}](https://pypi.org/project/"
            f"{source.project}/{source.version}/) | {source.version} | "
            f"`{source.sha256}` | {source.license} | {links or 'none in the wheel'} |"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
