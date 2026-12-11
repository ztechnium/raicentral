"""Durable SIEM export outbox helpers (RAI-WP12)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rai_gateway.identity.authority_snapshot import digest_payload
from rai_gateway.models.siem_export import SiemExportOutbox
from rai_gateway.siem_export.redact import redact_export_payload
from rai_gateway.siem_export.schema import SCHEMA_VERSION, build_audit_event
from rai_gateway.siem_export.signing import (
    resolve_export_hmac_key,
    sign_export_envelope,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def enqueue_export_event(
    db: Session,
    *,
    event_id: str,
    event_type: str,
    payload: dict[str, Any],
    occurred_at: datetime | None = None,
    actor: str | None = None,
    resource_ref: str | None = None,
    seq: int | None = None,
    entry_hash: str | None = None,
    destination: str | None = None,
) -> tuple[SiemExportOutbox | None, bool]:
    """Enqueue a signed redacted export event.

    Returns ``(row, created)``. When ``event_id`` already exists, returns the
    existing row and ``created=False`` (deduplication).
    """
    existing = (
        db.query(SiemExportOutbox)
        .filter(SiemExportOutbox.event_id == event_id)
        .one_or_none()
    )
    if existing is not None:
        return existing, False

    safe_payload = redact_export_payload(payload)
    payload_digest = digest_payload(safe_payload)
    envelope = build_audit_event(
        event_id=event_id,
        event_type=event_type,
        payload=safe_payload,
        payload_digest=payload_digest,
        occurred_at=occurred_at,
        actor=actor,
        resource_ref=resource_ref,
        seq=seq,
        entry_hash=entry_hash,
    )
    key, key_id = resolve_export_hmac_key()
    signature = sign_export_envelope(envelope, key=key, key_id=key_id)
    now = _utcnow()
    row = SiemExportOutbox(
        id=uuid4(),
        event_id=event_id,
        schema_version=SCHEMA_VERSION,
        event_type=event_type,
        payload=envelope,
        payload_digest=payload_digest,
        signature=signature,
        key_id=key_id,
        status="pending",
        attempt_count=0,
        available_at=now,
        processed_at=None,
        last_error=None,
        destination=destination,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        # Concurrent insert of the same event_id — treat as dedupe.
        existing = (
            db.query(SiemExportOutbox)
            .filter(SiemExportOutbox.event_id == event_id)
            .one()
        )
        return existing, False
    return row, True


def claim_pending(
    db: Session, *, limit: int = 50
) -> list[SiemExportOutbox]:
    now = _utcnow()
    query = (
        db.query(SiemExportOutbox)
        .filter(
            SiemExportOutbox.status == "pending",
            SiemExportOutbox.processed_at.is_(None),
            SiemExportOutbox.available_at <= now,
        )
        .order_by(SiemExportOutbox.available_at.asc())
        .limit(limit)
    )
    try:
        return query.with_for_update(skip_locked=True).all()
    except Exception:  # noqa: BLE001
        return query.all()


def mark_delivered(row: SiemExportOutbox) -> None:
    row.status = "delivered"
    row.processed_at = _utcnow()
    row.last_error = None


def mark_retry(row: SiemExportOutbox, *, error: str) -> None:
    row.attempt_count = int(row.attempt_count or 0) + 1
    row.last_error = error[:2000]
    row.status = "pending"
    delay = min(3600, 30 * (2 ** min(row.attempt_count, 6)))
    row.available_at = _utcnow() + timedelta(seconds=delay)
