"""The CLI refuses settings that would send traces outside the collector, that
Langfuse refuses, or that the MCP modes cannot use."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from lattice_agent import tracing

CLI = Path(sys.executable).parent / "lattice-agent"


@pytest.mark.parametrize("laminar_key", ["LMNR_PROJECT_API_KEY", "LMNR_BASE_URL"])
def test_run_refuses_laminar_export(laminar_key: str, tmp_path: Path) -> None:
    run = _run_cli(tmp_path, {laminar_key: "set-by-test"})

    assert run.returncode == 2
    assert f"unset {laminar_key}" in run.stderr
    assert run.stdout == ""


def test_run_refuses_an_environment_that_langfuse_refuses(tmp_path: Path) -> None:
    run = _run_cli(tmp_path, {tracing.ENVIRONMENT_KEY: "Production"})

    assert run.returncode == 2
    assert "is not a Langfuse environment" in run.stderr
    assert run.stdout == ""


def test_run_refuses_mcp_config(tmp_path: Path) -> None:
    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers": {"docs": {"url": "https://x", "env": {}}}}')

    run = _run_cli(tmp_path, {}, "--mcp-config", str(config))

    assert run.returncode == 2
    assert "is not a valid MCP config" in run.stderr
    assert run.stdout == ""


@pytest.mark.parametrize(
    ("options", "error"),
    [
        (
            ["--mcp-mode", "native", "--mcp-search", "semantic"],
            "--mcp-search and --mcp-mount work only with --mcp-mode mcpfs",
        ),
        (
            ["--mcp-mode", "native", "--mcp-mount", "/tmp/mcp"],
            "--mcp-search and --mcp-mount work only with --mcp-mode mcpfs",
        ),
        (
            ["--mcp-mode", "fuse"],
            "invalid choice: 'fuse' (choose from 'mcpfs', 'native')",
        ),
        (
            ["--mcp-search", "fuzzy"],
            "invalid choice: 'fuzzy' (choose from 'literal', 'semantic')",
        ),
        (
            ["--max-steps", "0"],
            "argument --max-steps: expected a whole number of 1 or more, got '0'",
        ),
        (
            ["--max-steps", "ten"],
            "argument --max-steps: expected a whole number of 1 or more, got 'ten'",
        ),
    ],
    ids=[
        "native-search",
        "native-mount",
        "unknown-mode",
        "unknown-search",
        "zero-steps",
        "word-steps",
    ],
)
def test_run_refuses_mcp_options(
    tmp_path: Path, options: list[str], error: str
) -> None:
    run = _run_cli(tmp_path, {}, *options)

    assert run.returncode == 2
    assert error in run.stderr
    assert run.stdout == ""


def _run_cli(
    workspace: Path, settings: dict[str, str], *options: str
) -> subprocess.CompletedProcess[str]:
    """Runs a task with the settings, and an LLM URL that nothing listens on.

    An agent that starts fails on its first LLM call, so it cannot pass a test.
    """
    env = os.environ | {
        "LLM_MODEL": "openai/gpt-4o-mini",
        "LLM_BASE_URL": "http://127.0.0.1:9/v1",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318",
        **settings,
    }
    return subprocess.run(
        [str(CLI), "run", "say hi", "--workspace", str(workspace), *options],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
