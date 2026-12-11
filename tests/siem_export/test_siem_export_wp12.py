"""RAI-WP12 generic audit / SIEM export tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.audit_integrity.service import AuditIntegrityService
from rai_gateway.models.audit_integrity import AuditCheckpoint, AuditTrailEntry
from rai_gateway.models.siem_export import SiemExportOutbox
from rai_gateway.siem_export.schema import SCHEMA_VERSION, validate_schema_fields
from rai_gateway.siem_export.service import SiemExportService
from rai_gateway.siem_export.signing import (
    resolve_export_hmac_key,
    sign_export_envelope,
    verify_export_signature,
)


class _FailingSink:
    def __init__(self) -> None:
        self.calls = 0

    def deliver(self, envelope, *, signature: str, key_id: str) -> None:
        self.calls += 1
        raise RuntimeError("sink unavailable")


class _RecordingSink:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def deliver(self, envelope, *, signature: str, key_id: str) -> None:
        self.events.append(
            {"envelope": envelope, "signature": signature, "key_id": key_id}
        )


@pytest.fixture(autouse=True)
def _clear_tables(db_session):
    db_session.query(SiemExportOutbox).delete()
    db_session.query(AuditCheckpoint).delete()
    db_session.query(AuditTrailEntry).delete()
    db_session.commit()


def test_schema_version_and_required_fields(db_session) -> None:
    audit = AuditIntegrityService(db_session)
    entry = audit.append(
        event_type="policy.deny",
        payload={"decision": "DENY", "api_key": "sk-should-redact"},
        actor="agent-1",
    )
    db_session.commit()

    svc = SiemExportService(db_session, sink=_RecordingSink())
    row, created = svc.enqueue_from_audit_entry(entry)
    db_session.commit()
    assert created is True
    assert row is not None
    assert row.schema_version == SCHEMA_VERSION
    envelope = row.payload
    assert validate_schema_fields(envelope) == []
    assert envelope["payload"]["api_key"] == "[REDACTED]"
    assert envelope["payload"]["decision"] == "DENY"


def test_signed_export_verifies_and_rejects_tamper(db_session) -> None:
    audit = AuditIntegrityService(db_session)
    entry = audit.append(event_type="tool.allow", payload={"tool": "search"})
    db_session.commit()
    svc = SiemExportService(db_session)
    row, _ = svc.enqueue_from_audit_entry(entry)
    db_session.commit()
    assert svc.verify_outbox_row(row) is True

    key, key_id = resolve_export_hmac_key()
    envelope = dict(row.payload)
    assert verify_export_signature(
        envelope, signature=row.signature, key=key, key_id=key_id
    )

    # Mutate event_type without resigning.
    tampered = dict(envelope)
    tampered["event_type"] = "tool.deny"
    assert (
        verify_export_signature(
            tampered, signature=row.signature, key=key, key_id=key_id
        )
        is False
    )

    wrong_sig = sign_export_envelope(envelope, key=b"wrong-key", key_id=key_id)
    assert (
        verify_export_signature(envelope, signature=wrong_sig, key=key, key_id=key_id)
        is False
    )


def test_deduplication_on_event_id(db_session) -> None:
    audit = AuditIntegrityService(db_session)
    entry = audit.append(event_type="approval.granted", payload={"id": "a1"})
    db_session.commit()
    svc = SiemExportService(db_session)
    row1, created1 = svc.enqueue_from_audit_entry(entry)
    row2, created2 = svc.enqueue_from_audit_entry(entry)
    db_session.commit()
    assert created1 is True
    assert created2 is False
    assert row1.id == row2.id
    assert db_session.query(SiemExportOutbox).count() == 1


def test_outbox_retry_increments_and_delays(db_session) -> None:
    audit = AuditIntegrityService(db_session)
    entry = audit.append(event_type="risk.finding", payload={"sev": "high"})
    db_session.commit()
    sink = _FailingSink()
    svc = SiemExportService(db_session, sink=sink)
    row, _ = svc.enqueue_from_audit_entry(entry)
    db_session.commit()

    before = row.available_at
    stats = svc.process_outbox()
    db_session.commit()
    db_session.refresh(row)
    assert stats["failed"] == 1
    assert stats["delivered"] == 0
    assert row.attempt_count == 1
    assert row.status == "pending"
    assert row.processed_at is None
    assert row.last_error == "sink unavailable"
    assert row.available_at > before
    assert sink.calls == 1


def test_process_outbox_delivers_and_marks_done(db_session) -> None:
    audit = AuditIntegrityService(db_session)
    audit.append(event_type="e1", payload={"n": 1})
    audit.append(event_type="e2", payload={"n": 2})
    db_session.commit()
    sink = _RecordingSink()
    svc = SiemExportService(db_session, sink=sink)
    summary = svc.export_audit_range()
    db_session.commit()
    assert summary["created"] == 2

    stats = svc.process_outbox()
    db_session.commit()
    assert stats["delivered"] == 2
    assert len(sink.events) == 2
    rows = db_session.query(SiemExportOutbox).all()
    assert all(r.status == "delivered" and r.processed_at is not None for r in rows)

    # Second pass should claim nothing.
    again = svc.process_outbox()
    assert again["claimed"] == 0


def test_pending_not_claimed_before_available_at(db_session) -> None:
    audit = AuditIntegrityService(db_session)
    entry = audit.append(event_type="delay", payload={})
    db_session.commit()
    sink = _RecordingSink()
    svc = SiemExportService(db_session, sink=sink)
    row, _ = svc.enqueue_from_audit_entry(entry)
    row.available_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db_session.commit()
    stats = svc.process_outbox()
    assert stats["claimed"] == 0
    assert sink.events == []
