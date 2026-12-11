"""Export-safe redaction for SIEM payloads (RAI-WP12)."""

from __future__ import annotations

from typing import Any

from rai_gateway.evidence.redaction import redact_secrets


def redact_export_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Return a redacted copy safe for durable SIEM outbox persistence."""
    if payload is None:
        return {}
    scrubbed = redact_secrets(payload)
    if not isinstance(scrubbed, dict):
        return {"content_status": "REDACTION_FAILED", "reason": "non_dict_payload"}
    return scrubbed
