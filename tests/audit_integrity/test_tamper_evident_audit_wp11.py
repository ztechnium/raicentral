"""RAI-WP11 tamper-evident audit trail tests."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from rai_gateway.audit_integrity.canonical import canonical_payload_hash
from rai_gateway.audit_integrity.service import AuditIntegrityService
from rai_gateway.audit_integrity.signing import resolve_hmac_key
from rai_gateway.audit_integrity.verifier import verify_chain, verify_checkpoint
from rai_gateway.models.audit_integrity import AuditCheckpoint, AuditTrailEntry


@pytest.fixture(autouse=True)
def _clear_audit_tables(db_session):
    db_session.query(AuditCheckpoint).delete()
    db_session.query(AuditTrailEntry).delete()
    db_session.commit()


def test_canonical_hash_is_key_order_independent() -> None:
    a = canonical_payload_hash({"b": 1, "a": {"z": True, "y": [2, 1]}})
    b = canonical_payload_hash({"a": {"y": [2, 1], "z": True}, "b": 1})
    assert a == b
    assert len(a) == 64


def test_append_builds_verifiable_chain(db_session) -> None:
    svc = AuditIntegrityService(db_session)
    svc.append(event_type="policy.deny", payload={"decision": "DENY"}, actor="agent-1")
    svc.append(
        event_type="approval.granted",
        payload={"approval_id": "a1"},
        actor="reviewer",
    )
    db_session.commit()
    entries = svc.list_entries()
    result = verify_chain(entries, expected_prev_hash=None, expected_from_seq=1)
    assert result.ok
    assert result.from_seq == 1
    assert result.to_seq == 2


def test_payload_tamper_fails_verify(db_session) -> None:
    svc = AuditIntegrityService(db_session)
    row = svc.append(event_type="tool.allow", payload={"tool": "search"})
    db_session.commit()
    # Mutate stored payload without updating hashes (adversarial DB edit).
    db_session.query(AuditTrailEntry).filter(AuditTrailEntry.id == row.id).update(
        {"payload": {"tool": "exfiltrate"}}
    )
    db_session.commit()
    entries = svc.list_entries()
    result = verify_chain(entries, expected_from_seq=1)
    assert result.ok is False
    assert any(i.code == "PAYLOAD_TAMPER" for i in result.issues)


def test_checkpoint_signature_and_independent_verify(db_session) -> None:
    svc = AuditIntegrityService(db_session)
    svc.append(event_type="e1", payload={"n": 1})
    svc.append(event_type="e2", payload={"n": 2})
    db_session.commit()
    checkpoint = svc.create_checkpoint(notes="anchor-1")
    db_session.commit()
    result = svc.verify_against_checkpoint(checkpoint)
    assert result.ok

    key, _ = resolve_hmac_key()
    entries = svc.list_entries(from_seq=1, to_seq=2)
    independent = verify_checkpoint(
        from_seq=int(checkpoint.from_seq),
        to_seq=int(checkpoint.to_seq),
        entry_count=int(checkpoint.entry_count),
        chain_root=str(checkpoint.chain_root),
        signature=str(checkpoint.signature),
        key_id=str(checkpoint.key_id),
        key=key,
        entries=entries,
        expected_prev_hash=None,
    )
    assert independent.ok


def test_wrong_key_rejects_checkpoint(db_session) -> None:
    svc = AuditIntegrityService(db_session)
    svc.append(event_type="e1", payload={"n": 1})
    db_session.commit()
    checkpoint = svc.create_checkpoint()
    db_session.commit()
    entries = svc.list_entries()
    bad = verify_checkpoint(
        from_seq=int(checkpoint.from_seq),
        to_seq=int(checkpoint.to_seq),
        entry_count=int(checkpoint.entry_count),
        chain_root=str(checkpoint.chain_root),
        signature=str(checkpoint.signature),
        key_id=str(checkpoint.key_id),
        key=b"wrong-key-material",
        entries=entries,
    )
    assert bad.ok is False
    assert any(i.code == "CHECKPOINT_SIGNATURE_INVALID" for i in bad.issues)


def test_deletion_detected_against_trusted_anchor(db_session) -> None:
    svc = AuditIntegrityService(db_session)
    svc.append(event_type="e1", payload={"n": 1})
    mid = svc.append(event_type="e2", payload={"n": 2})
    svc.append(event_type="e3", payload={"n": 3})
    db_session.commit()
    checkpoint = svc.create_checkpoint()
    db_session.commit()

    db_session.delete(mid)
    db_session.commit()

    assert svc.detect_deletion_since_checkpoint(checkpoint) is True
    result = svc.verify_against_checkpoint(checkpoint)
    assert result.ok is False
    assert result.deletion_detected or any(
        i.code in {"SEQUENCE_GAP", "CHECKPOINT_COUNT_MISMATCH", "PREV_HASH_MISMATCH"}
        for i in result.issues
    )


def test_occurred_at_bound_into_entry_hash(db_session) -> None:
    svc = AuditIntegrityService(db_session)
    when = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    row = svc.append(
        event_type="timed",
        payload={"ok": True},
        occurred_at=when,
    )
    db_session.commit()
    # Changing occurred_at without recomputing hash must fail verification.
    db_session.query(AuditTrailEntry).filter(AuditTrailEntry.id == row.id).update(
        {"occurred_at": datetime(2026, 1, 2, 3, 4, 6, tzinfo=timezone.utc)}
    )
    db_session.commit()
    result = verify_chain(svc.list_entries(), expected_from_seq=1)
    assert result.ok is False
    assert any(i.code == "ENTRY_HASH_MISMATCH" for i in result.issues)
