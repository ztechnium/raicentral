"""Versioned SIEM / audit export event schema (RAI-WP12)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

SCHEMA_VERSION = "raicentral.audit.v1"
SCHEMA_FIELDS = frozenset(
    {
        "schema_version",
        "event_id",
        "event_type",
        "occurred_at",
        "actor",
        "resource_ref",
        "seq",
        "entry_hash",
        "payload",
        "payload_digest",
        "producer",
    }
)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_audit_event(
    *,
    event_id: str,
    event_type: str,
    payload: dict[str, Any],
    payload_digest: str,
    occurred_at: datetime | str | None = None,
    actor: str | None = None,
    resource_ref: str | None = None,
    seq: int | None = None,
    entry_hash: str | None = None,
    producer: str = "raicentral",
) -> dict[str, Any]:
    """Build a versioned export envelope (unsigned)."""
    if isinstance(occurred_at, datetime):
        when = occurred_at
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        occurred_iso = when.isoformat()
    elif occurred_at:
        occurred_iso = str(occurred_at)
    else:
        occurred_iso = _utcnow_iso()

    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id,
        "event_type": event_type,
        "occurred_at": occurred_iso,
        "actor": actor,
        "resource_ref": resource_ref,
        "seq": seq,
        "entry_hash": entry_hash,
        "payload": payload,
        "payload_digest": payload_digest,
        "producer": producer,
    }


def validate_schema_fields(envelope: dict[str, Any]) -> list[str]:
    """Return missing required top-level fields."""
    return sorted(f for f in SCHEMA_FIELDS if f not in envelope)
