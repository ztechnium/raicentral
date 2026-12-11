"""Canonical destination/content binding digests for message interception."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from rai_gateway.message_interception.domain import (
    ContentBinding,
    ContentCaptureMode,
    DestinationBinding,
)


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): _normalize(v) for k, v in sorted(value.items(), key=lambda x: x[0])
        }
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, float):
        return format(value, ".15g")
    if value is None:
        return None
    return value


def canonical_json_bytes(payload: Any) -> bytes:
    normalized = _normalize(payload)
    return json.dumps(
        normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_bytes(content: str | bytes | dict[str, Any]) -> bytes:
    if isinstance(content, bytes):
        return content
    if isinstance(content, str):
        return content.encode("utf-8")
    return canonical_json_bytes(content)


def bind_content(
    content: str | bytes | dict[str, Any],
    *,
    media_type: str | None = None,
    capture_mode: str = ContentCaptureMode.HASH_ONLY.value,
) -> ContentBinding:
    raw = content_bytes(content)
    return ContentBinding(
        content_digest=sha256_hex(raw),
        byte_length=len(raw),
        capture_mode=capture_mode,
        media_type=media_type,
    )


def destination_digest(destination: DestinationBinding) -> str:
    payload = {
        "kind": destination.kind,
        "identifier": destination.identifier,
        "attributes": destination.attributes or {},
    }
    return sha256_hex(canonical_json_bytes(payload))


def binding_digest(
    *,
    direction: str,
    destination: DestinationBinding,
    content: ContentBinding,
) -> str:
    """Bind direction + destination + content into one immutable digest."""
    payload = {
        "direction": direction,
        "destination_digest": destination_digest(destination),
        "content_digest": content.content_digest,
        "byte_length": content.byte_length,
        "media_type": content.media_type,
    }
    return sha256_hex(canonical_json_bytes(payload))
