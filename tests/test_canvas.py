"""lattice-agent canvas starts Agent Canvas with traces to the lattice collector."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from importlib.metadata import distribution, version
from pathlib import Path

import pytest

from lattice_agent import canvas, tracing

CLI = Path(sys.executable).parent / "lattice-agent"
SETTINGS = canvas.CanvasSettings(user_id="andy", tenant="acme", port=8123)
# Stands in for npx: it records how the launcher started it, then exits.
FAKE_NPX = f"""#!{sys.executable}
import json, os, sys
with open(os.environ["CANVAS_RECORD"], "w") as record:
    json.dump({{"args": sys.argv[1:], "env": dict(os.environ)}}, record)
"""


def test_build_env_sends_each_chat_turn_to_the_collector() -> None:
    base = {
        "PATH": "/usr/bin",
        "OH_AGENT_SERVER_GIT_REF": "main",
        tracing.ENVIRONMENT_KEY: "e2e",
    }

    env = canvas.build_env(base, SETTINGS)

    assert env["PATH"] == "/usr/bin"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == canvas.COLLECTOR_ENDPOINT
    assert env["OTEL_EXPORTER_OTLP_PROTOCOL"] == "http/protobuf"
    assert env["OPENHANDS_OBSERVABILITY_ROOT_SCOPE"] == "turn"
    assert env["OPENHANDS_OBSERVABILITY_TAGS"] == "lattice-agent,chat"
    assert json.loads(env["OPENHANDS_OBSERVABILITY_METADATA"]) == {
        "harness_version": version("lattice-agent"),
        "environment": "e2e",
        "user": "andy",
        "tenant": "acme",
    }
    assert env["DO_NOT_TRACK"] == "1"
    assert env["VITE_DO_NOT_TRACK"] == "1"
    assert env["AGENT_CANVAS_DISABLE_TELEMETRY"] == "1"
    assert Path(env["OH_CANVAS_SAFE_STATE_DIR"]).parts[-3:] == (
        ".lattice-agent",
        "canvas",
        "agent-canvas",
    )
    assert env["OH_CANVAS_SAFE_BACKEND_PORT"] == "18100"
    assert env["OH_CANVAS_SAFE_AUTOMATION_PORT"] == "18101"
    # The launcher selects the agent server source, not the user environment.
    assert "OH_AGENT_SERVER_GIT_REF" not in env
    assert not [key for key in env if key.startswith("LMNR_")]


def test_build_env_refuses_laminar_export() -> None:
    with pytest.raises(tracing.TracingError, match="unset LMNR_PROJECT_API_KEY"):
        canvas.build_env({"LMNR_PROJECT_API_KEY": "set-by-test"}, SETTINGS)


def test_select_agent_server_runs_a_pypi_release(tmp_path: Path) -> None:
    source = canvas.select_agent_server(None, "1.66.0", tmp_path)

    assert source == {"OH_AGENT_SERVER_VERSION": "1.66.0"}


def test_select_agent_server_checks_out_a_git_commit_once(tmp_path: Path) -> None:
    repo = tmp_path / "software-agent-sdk"
    commit_id = _make_repo(repo, ["openhands-agent-server", "openhands-sdk"])
    direct_url = json.dumps(
        {"url": repo.as_uri(), "vcs_info": {"vcs": "git", "commit_id": commit_id}}
    )
    cache_dir = tmp_path / "cache"

    source = canvas.select_agent_server(direct_url, "1.66.0", cache_dir)

    checkout = Path(source["OH_AGENT_SERVER_LOCAL_PATH"])
    assert checkout == cache_dir / commit_id
    assert (checkout / "openhands-agent-server" / "README").read_text() == "x\n"
    assert [path.name for path in cache_dir.iterdir()] == [commit_id]
    # The next start uses the checkout: without the repository, a download fails.
    shutil.rmtree(repo)
    again = canvas.select_agent_server(direct_url, "1.66.0", cache_dir)
    assert again == source


def test_select_agent_server_refuses_a_directory_install(tmp_path: Path) -> None:
    direct_url = json.dumps({"url": "file:///src/sdk", "dir_info": {"editable": True}})

    with pytest.raises(canvas.CanvasError, match="PyPI release or a git commit"):
        canvas.select_agent_server(direct_url, "1.66.0", tmp_path)


@pytest.fixture
def collector() -> Iterator[str]:
    server = socket.create_server(("127.0.0.1", 0))
    yield f"http://127.0.0.1:{server.getsockname()[1]}"
    server.close()


def test_canvas_command_starts_agent_canvas(collector: str, tmp_path: Path) -> None:
    env = _command_env(tmp_path, collector)
    expected_source = _prepare_sdk_source(Path(env["XDG_CACHE_HOME"]))

    run = _run_canvas(env)

    assert run.returncode == 0, run.stderr
    record = json.loads(Path(env["CANVAS_RECORD"]).read_text())
    assert record["args"] == [
        "--yes",
        "@openhands/agent-canvas@1.50.0",
        "--host",
        "127.0.0.1",
        "--port",
        "8123",
    ]
    started_env = record["env"]
    assert started_env["OTEL_EXPORTER_OTLP_ENDPOINT"] == collector
    assert started_env["OPENHANDS_OBSERVABILITY_ROOT_SCOPE"] == "turn"
    metadata = json.loads(started_env["OPENHANDS_OBSERVABILITY_METADATA"])
    assert metadata["user"] == "andy"
    assert metadata["tenant"] == "acme"
    assert started_env["DO_NOT_TRACK"] == "1"
    for key, value in expected_source.items():
        assert started_env[key] == value


def test_canvas_command_stops_when_the_collector_is_down(tmp_path: Path) -> None:
    closed = socket.create_server(("127.0.0.1", 0))
    endpoint = f"http://127.0.0.1:{closed.getsockname()[1]}"
    closed.close()
    env = _command_env(tmp_path, endpoint)

    run = _run_canvas(env)

    assert run.returncode == 2
    assert f"no collector answers at {endpoint}" in run.stderr
    assert "docker compose -f deploy/compose.yaml up -d" in run.stderr
    assert not Path(env["CANVAS_RECORD"]).exists()


def _command_env(tmp_path: Path, endpoint: str) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ["npx", "uvx"]:
        fake = bin_dir / name
        fake.write_text(FAKE_NPX)
        fake.chmod(0o755)
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "OTEL_EXPORTER_OTLP_ENDPOINT": endpoint,
        "CANVAS_RECORD": str(tmp_path / "record.json"),
    }


def _prepare_sdk_source(cache_home: Path) -> dict[str, str]:
    """Returns the source the launcher selects for the installed SDK.

    For a git install, the test makes the checkout first, so the launcher does
    not download the SDK.
    """
    sdk = distribution("openhands-sdk")
    direct_url = sdk.read_text("direct_url.json")
    if direct_url is None:
        return {"OH_AGENT_SERVER_VERSION": sdk.version}
    commit_id = json.loads(direct_url)["vcs_info"]["commit_id"]
    checkout = cache_home / "lattice-agent" / "software-agent-sdk" / commit_id
    checkout.mkdir(parents=True)
    return {"OH_AGENT_SERVER_LOCAL_PATH": str(checkout)}


def _run_canvas(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    command = [str(CLI), "canvas", "--user-id", "andy", "--tenant", "acme"]
    return subprocess.run(
        [*command, "--port", "8123"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _make_repo(repo: Path, packages: list[str]) -> str:
    repo.mkdir()
    for package in packages:
        (repo / package).mkdir()
        (repo / package / "README").write_text("x\n")
    _git(repo, "init", "--quiet")
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "-m", "1")
    return _git(repo, "rev-parse", "HEAD").strip()


def _git(cwd: Path, *args: str) -> str:
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.com"]
    run = subprocess.run(
        ["git", *identity, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return run.stdout
