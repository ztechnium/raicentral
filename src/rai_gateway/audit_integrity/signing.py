"""HMAC signing for audit checkpoints (trusted anchors)."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from rai_gateway.core.config import settings
from rai_gateway.identity.authority_snapshot import digest_payload

DEFAULT_KEY_ID = "audit-integrity-v1"
ALGORITHM = "HMAC-SHA256"


def resolve_hmac_key() -> tuple[bytes, str]:
    """Return (key_bytes, key_id).

    Prefers ``AUDIT_INTEGRITY_HMAC_KEY``. Falls back to JWT secret outside
    production so local installs work; production should set a dedicated key.
    """
    dedicated = (getattr(settings, "audit_integrity_hmac_key", None) or "").strip()
    key_id = (
        getattr(settings, "audit_integrity_key_id", None) or DEFAULT_KEY_ID
    ).strip() or DEFAULT_KEY_ID
    if dedicated:
        return dedicated.encode("utf-8"), key_id
    if settings.environment == "production":
        raise RuntimeError(
            "AUDIT_INTEGRITY_HMAC_KEY is required when ENVIRONMENT=production"
        )
    return settings.jwt_secret_key.encode("utf-8"), key_id


def checkpoint_signing_payload(
    *,
    from_seq: int,
    to_seq: int,
    entry_count: int,
    chain_root: str,
    key_id: str,
    algorithm: str = ALGORITHM,
) -> dict[str, Any]:
    return {
        "algorithm": algorithm,
        "chain_root": chain_root,
        "entry_count": entry_count,
        "from_seq": from_seq,
        "key_id": key_id,
        "to_seq": to_seq,
    }


def sign_checkpoint_payload(payload: dict[str, Any], *, key: bytes) -> str:
    body = digest_payload(payload).encode("utf-8")
    return hmac.new(key, body, hashlib.sha256).hexdigest()


def verify_checkpoint_signature(
    payload: dict[str, Any], *, signature: str, key: bytes
) -> bool:
    expected = sign_checkpoint_payload(payload, key=key)
    return hmac.compare_digest(expected, signature)
