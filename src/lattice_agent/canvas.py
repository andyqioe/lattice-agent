"""Starts Agent Canvas, the OpenHands chat UI, with traces to the lattice collector.

Agent Canvas (npm @openhands/agent-canvas) runs a web UI, an OpenHands agent
server and an automation service. The agent server runs each chat with the
OpenHands SDK, and the SDK sends one trace per chat turn to the collector.
The launcher pins the Agent Canvas version, and it runs the agent server from
the same OpenHands SDK as the lattice-agent CLI.

This module does not import openhands.sdk.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.metadata import distribution
from pathlib import Path
from typing import Any, Final, NoReturn
from urllib.parse import urlsplit

from lattice_agent import tracing

CANVAS_PACKAGE: Final = "@openhands/agent-canvas@1.50.0"
COLLECTOR_ENDPOINT: Final = "http://127.0.0.1:4318"
DEFAULT_PORT: Final = 8100
DEFAULT_TENANT: Final = "local"
CHAT_TAG: Final = "chat"

# Agent Canvas uses ports 8000, 18000 and 18001 by default. Other ports let this
# canvas run next to an Agent Canvas that the user starts with its defaults.
_BACKEND_PORT: Final = 18100
_AUTOMATION_PORT: Final = 18101
# Agent Canvas installs the agent server from the source that one of these
# selects. The launcher sets the source, so a value from the user must not win.
_SOURCE_KEYS: Final = (
    "OH_AGENT_SERVER_LOCAL_PATH",
    "OH_AGENT_SERVER_GIT_REF",
    "OH_AGENT_SERVER_VERSION",
)
_SDK_DISTRIBUTION: Final = "openhands-sdk"
_CONNECT_TIMEOUT_S: Final = 2.0
_INSTALL_HINTS: Final = {
    "npx": "install Node.js 22 or later",
    "uvx": "install uv from https://docs.astral.sh/uv/",
    "git": "install git",
}


class CanvasError(RuntimeError):
    """The launcher cannot start Agent Canvas."""


@dataclass(frozen=True)
class CanvasSettings:
    user_id: str
    tenant: str
    port: int


@dataclass(frozen=True)
class _GitCommit:
    repo_url: str
    commit_id: str


def start(settings: CanvasSettings) -> NoReturn:
    """Replaces this process with Agent Canvas.

    Agent Canvas then gets Ctrl-C directly, and it stops the UI, the agent
    server and the automation service together.
    """
    npx = _require_command("npx")
    _require_command("uvx")
    env = build_env(os.environ, settings)
    _require_collector(tracing.read_endpoint(env))
    sdk = distribution(_SDK_DISTRIBUTION)
    env |= select_agent_server(
        sdk.read_text("direct_url.json"), sdk.version, _sdk_cache()
    )
    command = ["npx", "--yes", CANVAS_PACKAGE, "--host", "127.0.0.1"]
    os.execve(npx, [*command, "--port", str(settings.port)], env)


def build_env(base: Mapping[str, str], settings: CanvasSettings) -> dict[str, str]:
    """Returns the Agent Canvas environment, without the agent server source."""
    env = {key: value for key, value in base.items() if key not in _SOURCE_KEYS}
    tracing.apply_settings(env, default_endpoint=COLLECTOR_ENDPOINT)
    metadata = {
        **tracing.read_metadata(env),
        "user": settings.user_id,
        "tenant": settings.tenant,
    }
    state_dir = Path.home() / ".lattice-agent" / "canvas" / "agent-canvas"
    return env | {
        # Agent Canvas sends usage telemetry to PostHog unless these are set.
        # The agent server and the automation service read the first two. The
        # prebuilt UI reads only the third, at runtime.
        "DO_NOT_TRACK": "1",
        "VITE_DO_NOT_TRACK": "1",
        "AGENT_CANVAS_DISABLE_TELEMETRY": "1",
        # Each chat turn is one trace, so Langfuse shows a turn when it ends.
        "OPENHANDS_OBSERVABILITY_ROOT_SCOPE": "turn",
        "OPENHANDS_OBSERVABILITY_TAGS": f"{tracing.HARNESS_TAG},{CHAT_TAG}",
        "OPENHANDS_OBSERVABILITY_METADATA": json.dumps(metadata),
        # The canvas keeps its settings and chats apart from ~/.openhands, so it
        # does not change the state of an Agent Canvas of another version.
        "OH_CANVAS_SAFE_STATE_DIR": str(state_dir),
        "OH_CANVAS_SAFE_BACKEND_PORT": str(_BACKEND_PORT),
        "OH_CANVAS_SAFE_AUTOMATION_PORT": str(_AUTOMATION_PORT),
    }


def select_agent_server(
    direct_url: str | None, sdk_version: str, cache_dir: Path
) -> dict[str, str]:
    """Returns the setting that runs the agent server from the installed SDK.

    Args:
        direct_url: The PEP 610 direct_url.json of openhands-sdk. A PyPI release
            has none.
        sdk_version: The version of openhands-sdk.
        cache_dir: Where the launcher keeps a checkout of each SDK commit.
    """
    if direct_url is None:
        return {"OH_AGENT_SERVER_VERSION": sdk_version}
    commit = _parse_commit(json.loads(direct_url))
    return {"OH_AGENT_SERVER_LOCAL_PATH": str(_check_out(commit, cache_dir))}


def _parse_commit(direct_url: Mapping[str, Any]) -> _GitCommit:
    vcs_info = direct_url.get("vcs_info")
    if vcs_info is None:
        raise CanvasError(
            f"openhands-sdk comes from {direct_url.get('url')}: the chat can run "
            "the agent server only from a PyPI release or a git commit of the SDK"
        )
    return _GitCommit(repo_url=direct_url["url"], commit_id=vcs_info["commit_id"])


def _check_out(commit: _GitCommit, cache_dir: Path) -> Path:
    """Returns a checkout of the SDK commit, and makes it on the first call.

    The checkout appears complete or not at all, so an interrupted download
    does not leave a broken checkout behind.
    """
    checkout = cache_dir / commit.commit_id
    if checkout.is_dir():
        return checkout
    print(
        f"lattice-agent: downloading the OpenHands SDK at {commit.commit_id[:12]}",
        file=sys.stderr,
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".download-", dir=cache_dir))
    try:
        _fetch(commit, staging)
        _publish(staging, checkout)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return checkout


def _fetch(commit: _GitCommit, staging: Path) -> None:
    git = _require_command("git")
    steps = [
        ["init", "--quiet"],
        ["fetch", "--quiet", "--depth", "1", commit.repo_url, commit.commit_id],
        ["checkout", "--quiet", "--detach", "FETCH_HEAD"],
    ]
    for step in steps:
        run = subprocess.run(
            [git, "-C", str(staging), *step],
            capture_output=True,
            text=True,
            check=False,
        )
        if run.returncode != 0:
            raise CanvasError(
                f"cannot download {commit.repo_url} at {commit.commit_id}: "
                f"{run.stderr.strip()}"
            )


def _publish(staging: Path, checkout: Path) -> None:
    try:
        staging.rename(checkout)
    except OSError:
        # Another launcher made the same checkout first.
        if not checkout.is_dir():
            raise


def _sdk_cache() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache_home) / "lattice-agent" / "software-agent-sdk"


def _require_command(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise CanvasError(f"{name} is not on PATH: {_INSTALL_HINTS[name]}")
    return path


def _require_collector(endpoint: str | None) -> None:
    if endpoint is None:
        raise CanvasError("set an OTLP endpoint: the chat always sends traces")
    url = urlsplit(endpoint)
    default_port = 443 if url.scheme == "https" else 80
    address = (url.hostname or "127.0.0.1", url.port or default_port)
    try:
        socket.create_connection(address, timeout=_CONNECT_TIMEOUT_S).close()
    except OSError as error:
        raise CanvasError(
            f"no collector answers at {endpoint} ({error}). "
            "Start the stack: docker compose -f deploy/compose.yaml up -d"
        ) from error
