"""HMAC signing for SIEM export envelopes (RAI-WP12)."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from rai_gateway.audit_integrity.signing import ALGORITHM, resolve_hmac_key
from rai_gateway.identity.authority_snapshot import digest_payload

EXPORT_SIGNING_FIELDS = (
    "schema_version",
    "event_id",
    "event_type",
    "occurred_at",
    "actor",
    "resource_ref",
    "seq",
    "entry_hash",
    "payload_digest",
    "producer",
)


def export_signing_payload(envelope: dict[str, Any], *, key_id: str) -> dict[str, Any]:
    """Canonical subset used for signatures (excludes nested payload body)."""
    body = {field: envelope.get(field) for field in EXPORT_SIGNING_FIELDS}
    body["key_id"] = key_id
    body["algorithm"] = ALGORITHM
    return body


def sign_export_envelope(envelope: dict[str, Any], *, key: bytes, key_id: str) -> str:
    material = export_signing_payload(envelope, key_id=key_id)
    digest = digest_payload(material).encode("utf-8")
    return hmac.new(key, digest, hashlib.sha256).hexdigest()


def verify_export_signature(
    envelope: dict[str, Any],
    *,
    signature: str,
    key: bytes,
    key_id: str,
) -> bool:
    expected = sign_export_envelope(envelope, key=key, key_id=key_id)
    return hmac.compare_digest(expected, signature)


def resolve_export_hmac_key() -> tuple[bytes, str]:
    """Reuse WP11 audit integrity key material for export signatures."""
    return resolve_hmac_key()
