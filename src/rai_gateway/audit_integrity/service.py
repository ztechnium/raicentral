"""Append and checkpoint services for the tamper-evident audit trail."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy.orm import Session

from rai_gateway.audit_integrity.canonical import (
    GENESIS_HASH,
    canonical_payload_hash,
    chain_entry_hash,
)
from rai_gateway.audit_integrity.signing import (
    ALGORITHM,
    checkpoint_signing_payload,
    resolve_hmac_key,
    sign_checkpoint_payload,
)
from rai_gateway.audit_integrity.verifier import (
    ChainVerifyResult,
    verify_chain,
    verify_checkpoint,
)
from rai_gateway.models.audit_integrity import AuditCheckpoint, AuditTrailEntry


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuditIntegrityService:
    def __init__(self, db: Session) -> None:
        self._db = db

    def _tip(self) -> tuple[int, str]:
        row = (
            self._db.query(AuditTrailEntry).order_by(AuditTrailEntry.seq.desc()).first()
        )
        if row is None:
            return 0, GENESIS_HASH
        return int(row.seq), str(row.entry_hash)

    def append(
        self,
        *,
        event_type: str,
        payload: dict[str, Any],
        actor: str | None = None,
        resource_ref: str | None = None,
        occurred_at: datetime | None = None,
    ) -> AuditTrailEntry:
        last_seq, prev_hash = self._tip()
        seq = last_seq + 1
        when = occurred_at or _utcnow()
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        when = when.astimezone(timezone.utc)
        occurred_iso = when.isoformat()
        body = dict(payload)
        payload_hash = canonical_payload_hash(body)
        entry_hash = chain_entry_hash(
            seq=seq,
            prev_hash=prev_hash,
            event_type=event_type,
            occurred_at_iso=occurred_iso,
            payload_hash=payload_hash,
            actor=actor,
            resource_ref=resource_ref,
        )
        row = AuditTrailEntry(
            id=uuid4(),
            seq=seq,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            event_type=event_type,
            occurred_at=when,
            payload=body,
            payload_hash=payload_hash,
            actor=actor,
            resource_ref=resource_ref,
        )
        self._db.add(row)
        self._db.flush()
        return row

    def list_entries(
        self, *, from_seq: int | None = None, to_seq: int | None = None
    ) -> list[AuditTrailEntry]:
        q = self._db.query(AuditTrailEntry).order_by(AuditTrailEntry.seq.asc())
        if from_seq is not None:
            q = q.filter(AuditTrailEntry.seq >= from_seq)
        if to_seq is not None:
            q = q.filter(AuditTrailEntry.seq <= to_seq)
        return list(q.all())

    def create_checkpoint(
        self,
        *,
        from_seq: int | None = None,
        to_seq: int | None = None,
        notes: str | None = None,
    ) -> AuditCheckpoint:
        tip_seq, _ = self._tip()
        if tip_seq == 0:
            raise ValueError("Cannot checkpoint an empty audit trail")
        start = from_seq or 1
        end = to_seq or tip_seq
        if start < 1 or end < start:
            raise ValueError("Invalid checkpoint range")
        entries = self.list_entries(from_seq=start, to_seq=end)
        expected_prev = GENESIS_HASH if start == 1 else None
        if start > 1:
            prior = (
                self._db.query(AuditTrailEntry)
                .filter(AuditTrailEntry.seq == start - 1)
                .first()
            )
            if prior is None:
                raise ValueError("Missing prior entry for checkpoint range")
            expected_prev = prior.entry_hash
        result = verify_chain(
            entries, expected_prev_hash=expected_prev, expected_from_seq=start
        )
        if not result.ok or result.tip_hash is None:
            raise ValueError(
                "Cannot checkpoint: chain verification failed: "
                + "; ".join(i.code for i in result.issues)
            )
        key, key_id = resolve_hmac_key()
        signing_payload = checkpoint_signing_payload(
            from_seq=start,
            to_seq=end,
            entry_count=len(entries),
            chain_root=result.tip_hash,
            key_id=key_id,
            algorithm=ALGORITHM,
        )
        signature = sign_checkpoint_payload(signing_payload, key=key)
        checkpoint = AuditCheckpoint(
            id=uuid4(),
            from_seq=start,
            to_seq=end,
            entry_count=len(entries),
            chain_root=result.tip_hash,
            signature=signature,
            key_id=key_id,
            algorithm=ALGORITHM,
            notes=notes,
            signed_at=_utcnow(),
        )
        self._db.add(checkpoint)
        self._db.flush()
        return checkpoint

    def verify_against_checkpoint(
        self, checkpoint: AuditCheckpoint
    ) -> ChainVerifyResult:
        key, _ = resolve_hmac_key()
        entries = self.list_entries(
            from_seq=int(checkpoint.from_seq), to_seq=int(checkpoint.to_seq)
        )
        expected_prev = GENESIS_HASH if int(checkpoint.from_seq) == 1 else None
        if int(checkpoint.from_seq) > 1:
            prior = (
                self._db.query(AuditTrailEntry)
                .filter(AuditTrailEntry.seq == int(checkpoint.from_seq) - 1)
                .one_or_none()
            )
            expected_prev = prior.entry_hash if prior else None
        return verify_checkpoint(
            from_seq=int(checkpoint.from_seq),
            to_seq=int(checkpoint.to_seq),
            entry_count=int(checkpoint.entry_count),
            chain_root=str(checkpoint.chain_root),
            signature=str(checkpoint.signature),
            key_id=str(checkpoint.key_id),
            key=key,
            algorithm=str(checkpoint.algorithm or ALGORITHM),
            entries=entries,
            expected_prev_hash=expected_prev,
        )

    def detect_deletion_since_checkpoint(self, checkpoint: AuditCheckpoint) -> bool:
        """True when entries covered by the checkpoint are missing or gapped."""
        count = (
            self._db.query(func.count(AuditTrailEntry.id))
            .filter(
                AuditTrailEntry.seq >= checkpoint.from_seq,
                AuditTrailEntry.seq <= checkpoint.to_seq,
            )
            .scalar()
            or 0
        )
        if int(count) != int(checkpoint.entry_count):
            return True
        result = self.verify_against_checkpoint(checkpoint)
        return result.deletion_detected or (not result.ok)
