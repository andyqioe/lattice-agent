"""The CLI refuses settings that would send traces outside the collector."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

CLI = Path(sys.executable).parent / "lattice-agent"


@pytest.mark.parametrize("laminar_key", ["LMNR_PROJECT_API_KEY", "LMNR_BASE_URL"])
def test_run_refuses_laminar_export(laminar_key: str, tmp_path: Path) -> None:
    env = os.environ | {
        laminar_key: "set-by-test",
        "LLM_MODEL": "openai/gpt-4o-mini",
        # Nothing listens here, so a started agent would fail instead of pass.
        "LLM_BASE_URL": "http://127.0.0.1:9/v1",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318",
    }

    run = subprocess.run(
        [str(CLI), "run", "say hi", "--workspace", str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert run.returncode == 2
    assert f"unset {laminar_key}" in run.stderr
    assert run.stdout == ""
