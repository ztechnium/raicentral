"""Orchestration for audit → SIEM export (RAI-WP12)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from rai_gateway.audit_integrity.service import AuditIntegrityService
from rai_gateway.models.audit_integrity import AuditTrailEntry
from rai_gateway.models.siem_export import SiemExportOutbox
from rai_gateway.siem_export.delivery import DeliverySink, default_sink
from rai_gateway.siem_export.outbox import (
    claim_pending,
    enqueue_export_event,
    mark_delivered,
    mark_retry,
)
from rai_gateway.siem_export.signing import (
    resolve_export_hmac_key,
    verify_export_signature,
)


class SiemExportService:
    def __init__(self, db: Session, *, sink: DeliverySink | None = None) -> None:
        self._db = db
        self._sink = sink or default_sink()
        self._audit = AuditIntegrityService(db)

    def enqueue_from_audit_entry(
        self, entry: AuditTrailEntry, *, destination: str | None = None
    ) -> tuple[SiemExportOutbox | None, bool]:
        event_id = f"audit:{entry.entry_hash}"
        payload = entry.payload if isinstance(entry.payload, dict) else {}
        return enqueue_export_event(
            self._db,
            event_id=event_id,
            event_type=str(entry.event_type),
            payload=payload,
            occurred_at=entry.occurred_at,
            actor=entry.actor,
            resource_ref=entry.resource_ref,
            seq=int(entry.seq),
            entry_hash=str(entry.entry_hash),
            destination=destination,
        )

    def export_audit_range(
        self,
        *,
        from_seq: int | None = None,
        to_seq: int | None = None,
        destination: str | None = None,
    ) -> dict[str, int]:
        entries = self._audit.list_entries(from_seq=from_seq, to_seq=to_seq)
        created = 0
        skipped = 0
        for entry in entries:
            _, was_created = self.enqueue_from_audit_entry(
                entry, destination=destination
            )
            if was_created:
                created += 1
            else:
                skipped += 1
        return {"created": created, "deduplicated": skipped, "total": len(entries)}

    def verify_outbox_row(self, row: SiemExportOutbox) -> bool:
        key, _ = resolve_export_hmac_key()
        envelope = row.payload if isinstance(row.payload, dict) else {}
        return verify_export_signature(
            envelope,
            signature=str(row.signature),
            key=key,
            key_id=str(row.key_id),
        )

    def process_outbox(self, *, limit: int = 50) -> dict[str, int]:
        rows = claim_pending(self._db, limit=limit)
        delivered = 0
        failed = 0
        for row in rows:
            envelope = row.payload if isinstance(row.payload, dict) else {}
            if not self.verify_outbox_row(row):
                mark_retry(row, error="EXPORT_SIGNATURE_INVALID")
                failed += 1
                continue
            try:
                self._sink.deliver(
                    envelope,
                    signature=str(row.signature),
                    key_id=str(row.key_id),
                )
                mark_delivered(row)
                delivered += 1
            except Exception as exc:  # noqa: BLE001 — worker must continue
                mark_retry(row, error=str(exc))
                failed += 1
        return {"claimed": len(rows), "delivered": delivered, "failed": failed}

    def enqueue_ad_hoc(
        self,
        *,
        event_id: str,
        event_type: str,
        payload: dict[str, Any],
        **kwargs: Any,
    ) -> tuple[SiemExportOutbox | None, bool]:
        return enqueue_export_event(
            self._db,
            event_id=event_id,
            event_type=event_type,
            payload=payload,
            **kwargs,
        )
