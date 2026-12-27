"""Apply open sandbox sessions to governed tool calls.

RaiCentral does not run the tool in a container. It reads the path, host and
command arguments of the call and denies those the session's profile forbids.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.models.runtime_sandbox import SandboxSession
from rai_gateway.runtime_sandbox.domain import (
    ActionKind,
    AuthorizeDecision,
    SandboxSessionStatus,
)
from rai_gateway.runtime_sandbox.service import RuntimeSandboxService

_MAX_DEPTH = 12

_PATH_KEYS = frozenset(
    {
        "path",
        "paths",
        "file",
        "files",
        "filename",
        "filepath",
        "directory",
        "dir",
        "folder",
        "cwd",
        "workdir",
        "notebookpath",
        "targetfile",
        "source",
        "destination",
        "oldpath",
        "newpath",
    }
)
# These keys also carry non-path values, so only path-like text counts.
_AMBIGUOUS_PATH_KEYS = frozenset({"source", "destination", "file", "files"})
_NETWORK_KEYS = frozenset(
    {"url", "urls", "uri", "host", "hostname", "endpoint", "domain", "baseurl"}
)
_SHELL_KEYS = frozenset({"command", "cmd", "shell", "script", "commandline"})
_ENV_KEYS = frozenset({"envkey", "envvar", "environmentvariable"})


class SandboxInspectionError(ValueError):
    """The arguments could not be inspected completely."""


def _key(name: Any) -> str:
    return str(name).replace("_", "").replace("-", "").lower()


def _looks_like_path(text: str) -> bool:
    return "/" in text or "\\" in text or text.startswith((".", "~"))


def extract_actions(content: Any) -> list[dict[str, Any]]:
    """Sandbox-relevant operations found in tool arguments."""
    found: list[dict[str, Any]] = []

    def visit(value: Any, key: str, depth: int) -> None:
        if depth > _MAX_DEPTH:
            raise SandboxInspectionError("Tool arguments are nested too deeply")
        if isinstance(value, dict):
            for name, item in value.items():
                visit(item, _key(name), depth + 1)
            return
        if isinstance(value, (list, tuple)):
            if key in _SHELL_KEYS and value:
                found.append({"action_kind": ActionKind.SHELL.value})
                return
            for item in value:
                visit(item, key, depth + 1)
            return
        if not isinstance(value, str) or not value.strip():
            return
        text = value.strip()
        lowered = text.lower()
        if key in _SHELL_KEYS:
            found.append({"action_kind": ActionKind.SHELL.value})
        elif key in _ENV_KEYS:
            found.append({"action_kind": ActionKind.ENV_READ.value, "env_key": text})
        elif lowered.startswith("file:"):
            path = text[5:]
            found.append(
                {
                    "action_kind": ActionKind.FILE_WRITE.value,
                    "path": path[2:] if path.startswith("//") else path,
                }
            )
        elif key in _NETWORK_KEYS or (
            "://" in text and not any(c.isspace() for c in text)
        ):
            found.append(
                {"action_kind": ActionKind.NETWORK.value, "network_target": text}
            )
        elif key in _PATH_KEYS and (
            key not in _AMBIGUOUS_PATH_KEYS or _looks_like_path(text)
        ):
            found.append({"action_kind": ActionKind.FILE_WRITE.value, "path": text})

    visit(content, "", 0)
    return found


def sandbox_denial(
    db: Session,
    *,
    runtime_identity_id: UUID,
    ai_system_id: UUID | None,
    content: Any,
) -> dict[str, Any] | None:
    """First denial from any open session of this identity, else ``None``.

    Every open session applies, so the strictest profile wins.
    """
    sessions = (
        db.query(SandboxSession)
        .filter(
            SandboxSession.runtime_identity_id == runtime_identity_id,
            SandboxSession.status == SandboxSessionStatus.ACTIVE.value,
        )
        .order_by(SandboxSession.created_at.asc())
        .all()
    )
    if not sessions:
        return None
    actions = extract_actions(content)
    service = RuntimeSandboxService(db)
    for session in sessions:
        killed = service.kill_switch_status(
            runtime_identity_id=runtime_identity_id,
            ai_system_id=session.ai_system_id or ai_system_id,
        )
        if killed["blocked"]:
            return {**killed, "session_id": str(session.id)}
        for action in actions:
            result = service.authorize_action(session_id=session.id, **action)
            if result["decision"] != AuthorizeDecision.ALLOW.value:
                return result
    return None
