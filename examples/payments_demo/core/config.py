"""Connection settings. Every demo app takes these as input.

Nothing in an app is tied to one RAICentral install: point it at a different
base URL and runtime credential and it governs through that install instead.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class RaiConnection:
    base_url: str
    agent_key: str = field(repr=False)  # runtime credential; never printed
    integration_id: str  # the MCP server registered in RAICentral
    tools: Mapping[str, str]  # tool_key -> tool_id
    environment: str = "DEVELOPMENT"
    webhook_secret: str | None = field(default=None, repr=False)
    console_url: str = "http://localhost:3000"

    def __post_init__(self) -> None:
        parts = urlsplit(self.base_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ConfigError(f"base_url must be an http(s) URL, got {self.base_url!r}")
        if not self.agent_key.strip():
            raise ConfigError("agent_key (runtime credential) is required")
        if not self.integration_id:
            raise ConfigError("integration_id is required")

    @property
    def api(self) -> str:
        """Versioned API root."""
        return self.base_url.rstrip("/") + "/v1"

    def tool_id(self, tool_key: str) -> str:
        try:
            return self.tools[tool_key]
        except KeyError as exc:
            raise ConfigError(
                f"Tool {tool_key!r} is not registered in this connection"
            ) from exc

    def approval_url(self, approval_request_id: str) -> str:
        """Console page where an approver decides (the deep link used in alerts)."""
        return (
            f"{self.console_url.rstrip('/')}/governance/approvals/{approval_request_id}"
        )

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> RaiConnection:
        missing = [
            k for k in ("base_url", "agent_key", "integration_id") if not data.get(k)
        ]
        if missing:
            raise ConfigError(f"Missing connection fields: {', '.join(missing)}")
        return cls(
            base_url=str(data["base_url"]),
            agent_key=str(data["agent_key"]),
            integration_id=str(data["integration_id"]),
            tools=dict(data.get("tools") or {}),
            environment=str(data.get("environment") or "DEVELOPMENT"),
            webhook_secret=data.get("webhook_secret") or None,
            console_url=str(data.get("console_url") or "http://localhost:3000"),
        )

    @classmethod
    def from_file(cls, path: str | Path) -> RaiConnection:
        """Load a manifest written by a provisioning script (gitignored)."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigError(f"Connection file not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ConfigError(f"Connection file is not valid JSON: {path}") from exc
        return cls.from_mapping(data)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RaiConnection:
        """Read ``RAI_BASE_URL``, ``RAI_AGENT_KEY``, ``RAI_INTEGRATION_ID`` and
        ``RAI_TOOLS`` (JSON ``{"tool_key": "tool_id"}``)."""
        env = os.environ if env is None else env
        tools_raw = env.get("RAI_TOOLS", "{}")
        try:
            tools = json.loads(tools_raw)
        except json.JSONDecodeError as exc:
            raise ConfigError("RAI_TOOLS must be a JSON object") from exc
        return cls.from_mapping(
            {
                "base_url": env.get("RAI_BASE_URL", "http://localhost:8001"),
                "agent_key": env.get("RAI_AGENT_KEY", ""),
                "integration_id": env.get("RAI_INTEGRATION_ID", ""),
                "tools": tools,
                "environment": env.get("RAI_ENVIRONMENT"),
                "webhook_secret": env.get("RAI_WEBHOOK_SECRET"),
                "console_url": env.get("RAI_CONSOLE_URL"),
            }
        )

    @classmethod
    def load(cls, path: str | Path | None = None) -> RaiConnection:
        """Manifest file if given or ``RAI_CONNECTION_FILE`` is set, else the environment."""
        chosen = path or os.environ.get("RAI_CONNECTION_FILE")
        return cls.from_file(chosen) if chosen else cls.from_env()
