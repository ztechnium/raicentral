"""Escape / isolation classifiers for sandbox authorize (RAI-WP64)."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse

from rai_gateway.runtime_sandbox.domain import (
    ActionKind,
    AuthorizeDecision,
    DenyReason,
    EscapeClass,
)


def _normalize_roots(roots: list[str] | None) -> list[str]:
    out: list[str] = []
    for root in roots or []:
        r = (root or "").strip()
        if not r:
            continue
        # Always treat as absolute posix path for governance checks.
        if not r.startswith("/"):
            r = "/" + r
        out.append(PurePosixPath(r).as_posix().rstrip("/") or "/")
    return out


def path_is_within_roots(path: str, roots: list[str]) -> bool:
    """Return True if *path* resolves under one of the allowed roots (no escape)."""
    raw = (path or "").strip()
    if not raw:
        return False
    # Reject null bytes and Windows drive escapes in this Core classifier.
    if "\x00" in raw or "\\" in raw or (len(raw) >= 2 and raw[1] == ":"):
        return False
    candidate = PurePosixPath("/" + raw.lstrip("/")).as_posix()
    # Collapse . and .. via PurePosixPath parts manually to avoid OS follow.
    parts: list[str] = []
    for part in PurePosixPath(candidate).parts:
        if part in ("/", ""):
            continue
        if part == ".":
            continue
        if part == "..":
            if parts:
                parts.pop()
            else:
                return False
            continue
        parts.append(part)
    normalized = "/" + "/".join(parts) if parts else "/"
    for root in _normalize_roots(roots):
        if normalized == root or normalized.startswith(root.rstrip("/") + "/"):
            return True
    return False


def hostname_from_target(target: str) -> str | None:
    text = (target or "").strip()
    if not text or "\\" in text:
        return None
    if "://" in text:
        host = urlparse(text).hostname
        return host.lower() if host else None
    # host:port or bare hostname
    host = text.split("/")[0].split(":")[0].strip().lower()
    return host or None


def classify_action(
    *,
    action_kind: str,
    constraints: dict[str, Any] | None,
    path: str | None = None,
    network_target: str | None = None,
    env_key: str | None = None,
) -> dict[str, Any]:
    """Classify a proposed action against profile constraints.

    Fail closed: unknown action kinds and missing targets DENY.
    """
    constraints = constraints or {}
    kind = (action_kind or "").strip().upper()

    if kind in {ActionKind.FILE_READ.value, ActionKind.FILE_WRITE.value}:
        roots = constraints.get("allowed_path_roots") or []
        if not path_is_within_roots(path or "", list(roots)):
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": EscapeClass.PATH_ESCAPE.value,
                "reason_code": DenyReason.PATH_ESCAPE.value,
                "message": "Path escapes allowed sandbox roots",
            }
        return {
            "decision": AuthorizeDecision.ALLOW.value,
            "escape_class": EscapeClass.NONE.value,
            "reason_code": None,
            "message": "Path within sandbox roots",
        }

    if kind == ActionKind.NETWORK.value:
        mode = (constraints.get("network_mode") or "DENY_ALL").upper()
        allowlist = [
            h.strip().lower()
            for h in (constraints.get("network_allowlist") or [])
            if h and str(h).strip()
        ]
        host = hostname_from_target(network_target or "")
        if not host:
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": EscapeClass.NETWORK_ESCAPE.value,
                "reason_code": DenyReason.NETWORK_ESCAPE.value,
                "message": "Network target missing or invalid",
            }
        if mode == "DENY_ALL":
            allowed = False
        elif mode == "ALLOWLIST":
            allowed = host in allowlist
        else:
            # Unknown mode → fail closed
            allowed = False
        if not allowed:
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": EscapeClass.NETWORK_ESCAPE.value,
                "reason_code": DenyReason.NETWORK_ESCAPE.value,
                "message": f"Network host {host!r} not permitted by sandbox",
            }
        return {
            "decision": AuthorizeDecision.ALLOW.value,
            "escape_class": EscapeClass.NONE.value,
            "reason_code": None,
            "message": "Network target within allowlist",
        }

    if kind == ActionKind.SHELL.value:
        if not bool(constraints.get("allow_shell")):
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": EscapeClass.SHELL_ESCAPE.value,
                "reason_code": DenyReason.SHELL_ESCAPE.value,
                "message": "Shell execution not permitted in sandbox profile",
            }
        return {
            "decision": AuthorizeDecision.ALLOW.value,
            "escape_class": EscapeClass.NONE.value,
            "reason_code": None,
            "message": "Shell permitted by profile",
        }

    if kind == ActionKind.ENV_READ.value:
        if not bool(constraints.get("allow_env_read")):
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": EscapeClass.ENV_ESCAPE.value,
                "reason_code": DenyReason.ENV_ESCAPE.value,
                "message": "Environment read not permitted in sandbox profile",
            }
        # Even when allowed, block path-like keys that look like secret dumps of parent env
        key = (env_key or "").strip()
        if key and key.upper() in {"PATH", "LD_PRELOAD", "LD_LIBRARY_PATH"}:
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": EscapeClass.ENV_ESCAPE.value,
                "reason_code": DenyReason.ENV_ESCAPE.value,
                "message": f"Environment key {key!r} blocked as escape vector",
            }
        return {
            "decision": AuthorizeDecision.ALLOW.value,
            "escape_class": EscapeClass.NONE.value,
            "reason_code": None,
            "message": "Environment read permitted",
        }

    if kind == ActionKind.PROCESS.value:
        if not bool(constraints.get("allow_process")):
            return {
                "decision": AuthorizeDecision.DENY.value,
                "escape_class": EscapeClass.PROCESS_ESCAPE.value,
                "reason_code": DenyReason.PROCESS_ESCAPE.value,
                "message": "Process spawn not permitted in sandbox profile",
            }
        return {
            "decision": AuthorizeDecision.ALLOW.value,
            "escape_class": EscapeClass.NONE.value,
            "reason_code": None,
            "message": "Process spawn permitted",
        }

    return {
        "decision": AuthorizeDecision.DENY.value,
        "escape_class": EscapeClass.NONE.value,
        "reason_code": DenyReason.UNKNOWN_ACTION.value,
        "message": f"Unknown or unsupported action kind: {kind or '(empty)'}",
    }


def resolve_safe_path(path: str, roots: list[str]) -> str | None:
    """Return normalized path if inside roots, else None (for callers that need it)."""
    if path_is_within_roots(path, roots):
        parts: list[str] = []
        for part in PurePosixPath("/" + (path or "").lstrip("/")).parts:
            if part in ("/", "", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        return "/" + "/".join(parts) if parts else "/"
    return None
