"""Canonical hashing for tamper-evident audit payloads."""

from __future__ import annotations

import hashlib
from typing import Any

from rai_gateway.identity.authority_snapshot import canonical_json, digest_payload

GENESIS_HASH = "0" * 64


def canonical_payload_hash(payload: dict[str, Any]) -> str:
    return digest_payload(payload)


def chain_entry_hash(
    *,
    seq: int,
    prev_hash: str,
    event_type: str,
    occurred_at_iso: str,
    payload_hash: str,
    actor: str | None,
    resource_ref: str | None,
) -> str:
    """Hash binding sequence metadata to the previous chain tip."""
    material = {
        "seq": seq,
        "prev_hash": prev_hash,
        "event_type": event_type,
        "occurred_at": occurred_at_iso,
        "payload_hash": payload_hash,
        "actor": actor,
        "resource_ref": resource_ref,
    }
    return digest_payload(material)


def canonical_bytes(payload: dict[str, Any]) -> bytes:
    return canonical_json(payload).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
