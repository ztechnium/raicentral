"""Canonical fingerprints for MCP tool schemas."""

from __future__ import annotations

from typing import Any

from rai_gateway.identity.authority_snapshot import digest_payload


def normalize_schema(schema: dict[str, Any] | None) -> dict[str, Any]:
    if not schema:
        return {}
    # Drop volatile annotation-only keys if present.
    cleaned = {k: v for k, v in schema.items() if k not in {"$comment", "examples"}}
    return cleaned


def schema_fingerprint(schema: dict[str, Any] | None) -> str:
    return digest_payload(normalize_schema(schema))
