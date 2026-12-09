"""Reads the MCP config file that names the MCP servers of a run.

The agent reaches the servers in one of two ways: mcpfs mounts them as files,
or the agent connects to them as an MCP client. Both ways read this config.

This module does not import openhands.sdk.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError


class ConfigError(RuntimeError):
    """The MCP config cannot be read, or it is not valid."""


class _ServerBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    # A tool call or a resource read stops after this time. mcpfs uses 5 s when
    # the config does not set a time.
    timeout_s: PositiveInt | None = None


class StdioServer(_ServerBase):
    """An MCP server that starts as a local command and talks on stdio."""

    command: str
    args: tuple[str, ...] = ()


class HttpServer(_ServerBase):
    """An MCP server at a Streamable HTTP endpoint."""

    url: str


type Server = StdioServer | HttpServer


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    servers: dict[str, Server] = Field(alias="mcpServers", min_length=1)


def load_config(path: Path) -> dict[str, Server]:
    """Reads the servers of an MCP config file.

    The file is JSON with the mcpServers object of other MCP clients:
    {"mcpServers": {"NAME": {"command": "...", "args": [...]}}} for a local
    server, or {"mcpServers": {"NAME": {"url": "https://..."}}} for an HTTP
    server. Each server can also set "timeout_s".

    Raises:
        ConfigError: The file cannot be read, or it is not a valid config.
    """
    try:
        config = _Config.model_validate_json(path.read_bytes())
    except OSError as error:
        raise ConfigError(f"cannot read the MCP config: {error}") from error
    except ValidationError as error:
        raise ConfigError(
            f"{path} is not a valid MCP config: {_format_errors(error)}"
        ) from error
    return dict(config.servers)


def _format_errors(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, detail['loc'])) or 'file'}: {detail['msg']}"
        for detail in error.errors()
    )
