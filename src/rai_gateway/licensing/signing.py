"""HMAC signing for versioned license documents (CE / self-hosted)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from typing import Any

from rai_gateway.core.config import settings
from rai_gateway.licensing.domain import LicenseDocument


class LicenseKeyMissingError(RuntimeError):
    """No key to check license signatures with."""


def _signing_secret() -> bytes:
    """Resolve HMAC secret for license documents.

    ``RAI_LICENSE_SIGNING_KEY`` is required in production. Elsewhere a fixed
    development key is used, which anyone can read in this file.
    """
    raw = (os.environ.get("RAI_LICENSE_SIGNING_KEY") or "").strip()
    if not raw:
        if settings.environment.lower() == "production":
            raise LicenseKeyMissingError(
                "RAI_LICENSE_SIGNING_KEY is required in production"
            )
        raw = "rai-dev-license-signing-key-not-for-production"
    return raw.encode("utf-8")


def canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sign_payload(payload: dict[str, Any], *, secret: bytes | None = None) -> str:
    key = secret if secret is not None else _signing_secret()
    digest = hmac.new(key, canonical_json(payload), hashlib.sha256).hexdigest()
    return f"hmac-sha256:{digest}"


def verify_payload_signature(
    payload: dict[str, Any], signature: str, *, secret: bytes | None = None
) -> bool:
    if not signature or not signature.startswith("hmac-sha256:"):
        return False
    expected = sign_payload(payload, secret=secret)
    return hmac.compare_digest(expected, signature)


def sign_license_document(
    document: LicenseDocument, *, secret: bytes | None = None
) -> LicenseDocument:
    document.signature = sign_payload(document.canonical_payload(), secret=secret)
    return document


def verify_license_document(
    document: LicenseDocument, *, secret: bytes | None = None
) -> bool:
    if not document.signature:
        return False
    return verify_payload_signature(
        document.canonical_payload(), document.signature, secret=secret
    )
