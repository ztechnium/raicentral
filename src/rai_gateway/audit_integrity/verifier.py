"""Independent tamper-evident audit verifier (no write-side trust required)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

from rai_gateway.audit_integrity.canonical import (
    GENESIS_HASH,
    canonical_payload_hash,
    chain_entry_hash,
)
from rai_gateway.audit_integrity.signing import (
    checkpoint_signing_payload,
    verify_checkpoint_signature,
)


@dataclass(frozen=True)
class VerifyIssue:
    code: str
    message: str
    seq: int | None = None


@dataclass(frozen=True)
class ChainVerifyResult:
    ok: bool
    issues: tuple[VerifyIssue, ...]
    tip_hash: str | None = None
    from_seq: int | None = None
    to_seq: int | None = None

    @property
    def deletion_detected(self) -> bool:
        return any(i.code == "SEQUENCE_GAP" for i in self.issues)


def _as_dict(entry: Any) -> dict[str, Any]:
    if isinstance(entry, dict):
        return entry
    return {
        "seq": int(entry.seq),
        "prev_hash": entry.prev_hash,
        "entry_hash": entry.entry_hash,
        "event_type": entry.event_type,
        # Hashed in UTC on append; the database session may return another zone.
        "occurred_at": (
            entry.occurred_at.astimezone(timezone.utc).isoformat()
            if isinstance(entry.occurred_at, datetime) and entry.occurred_at.tzinfo
            else str(entry.occurred_at)
        ),
        "payload": entry.payload,
        "payload_hash": entry.payload_hash,
        "actor": entry.actor,
        "resource_ref": entry.resource_ref,
    }


def verify_chain(
    entries: Sequence[Any],
    *,
    expected_prev_hash: str | None = None,
    expected_from_seq: int | None = None,
) -> ChainVerifyResult:
    """Verify contiguous hash chain integrity and detect deletions/gaps."""
    issues: list[VerifyIssue] = []
    if not entries:
        return ChainVerifyResult(ok=True, issues=(), tip_hash=expected_prev_hash)

    rows = [_as_dict(e) for e in entries]
    rows.sort(key=lambda r: int(r["seq"]))

    first_seq = int(rows[0]["seq"])
    if expected_from_seq is not None and first_seq != expected_from_seq:
        issues.append(
            VerifyIssue(
                code="SEQUENCE_GAP",
                message="Chain does not start at expected sequence",
                seq=first_seq,
            )
        )

    prev = expected_prev_hash if expected_prev_hash is not None else GENESIS_HASH
    if expected_from_seq is None and first_seq == 1:
        prev = GENESIS_HASH
    elif expected_prev_hash is None and first_seq != 1:
        # Verifying a suffix without an anchor tip is unsafe for deletion detection.
        issues.append(
            VerifyIssue(
                code="MISSING_ANCHOR",
                message="Non-genesis chain requires expected_prev_hash",
                seq=first_seq,
            )
        )

    tip: str | None = prev
    last_seq: int | None = None
    for row in rows:
        seq = int(row["seq"])
        if last_seq is not None and seq != last_seq + 1:
            issues.append(
                VerifyIssue(
                    code="SEQUENCE_GAP",
                    message=f"Expected seq {last_seq + 1}, found {seq}",
                    seq=seq,
                )
            )
        payload = row.get("payload") or {}
        if not isinstance(payload, dict):
            issues.append(
                VerifyIssue(
                    code="INVALID_PAYLOAD", message="Payload must be an object", seq=seq
                )
            )
            last_seq = seq
            continue
        payload_hash = canonical_payload_hash(payload)
        if payload_hash != row.get("payload_hash"):
            issues.append(
                VerifyIssue(
                    code="PAYLOAD_TAMPER",
                    message="payload_hash does not match canonical payload",
                    seq=seq,
                )
            )
        if row.get("prev_hash") != tip and tip is not None:
            issues.append(
                VerifyIssue(
                    code="PREV_HASH_MISMATCH",
                    message="prev_hash does not match prior tip",
                    seq=seq,
                )
            )
        occurred = str(row.get("occurred_at") or "")
        expected_entry_hash = chain_entry_hash(
            seq=seq,
            prev_hash=str(row.get("prev_hash") or ""),
            event_type=str(row.get("event_type") or ""),
            occurred_at_iso=occurred,
            payload_hash=str(row.get("payload_hash") or ""),
            actor=row.get("actor"),
            resource_ref=row.get("resource_ref"),
        )
        if expected_entry_hash != row.get("entry_hash"):
            issues.append(
                VerifyIssue(
                    code="ENTRY_HASH_MISMATCH",
                    message="entry_hash does not match canonical chain material",
                    seq=seq,
                )
            )
        tip = str(row.get("entry_hash") or "")
        last_seq = seq

    ok = not issues
    return ChainVerifyResult(
        ok=ok,
        issues=tuple(issues),
        tip_hash=tip,
        from_seq=first_seq,
        to_seq=last_seq,
    )


def verify_checkpoint(
    *,
    from_seq: int,
    to_seq: int,
    entry_count: int,
    chain_root: str,
    signature: str,
    key_id: str,
    key: bytes,
    algorithm: str = "HMAC-SHA256",
    entries: Sequence[Any] | None = None,
    expected_prev_hash: str | None = None,
) -> ChainVerifyResult:
    """Verify a signed checkpoint and optionally the covered entry range."""
    issues: list[VerifyIssue] = []
    payload = checkpoint_signing_payload(
        from_seq=from_seq,
        to_seq=to_seq,
        entry_count=entry_count,
        chain_root=chain_root,
        key_id=key_id,
        algorithm=algorithm,
    )
    if not verify_checkpoint_signature(payload, signature=signature, key=key):
        issues.append(
            VerifyIssue(
                code="CHECKPOINT_SIGNATURE_INVALID",
                message="Checkpoint signature verification failed",
            )
        )

    chain = ChainVerifyResult(ok=not issues, issues=tuple(issues), tip_hash=chain_root)
    if entries is None:
        return chain

    covered = verify_chain(
        entries,
        expected_prev_hash=expected_prev_hash,
        expected_from_seq=from_seq,
    )
    merged = list(issues)
    merged.extend(covered.issues)
    if covered.to_seq is not None and covered.to_seq != to_seq:
        merged.append(
            VerifyIssue(
                code="CHECKPOINT_RANGE_MISMATCH",
                message="Covered entries do not end at checkpoint to_seq",
                seq=covered.to_seq,
            )
        )
    if covered.tip_hash is not None and covered.tip_hash != chain_root:
        merged.append(
            VerifyIssue(
                code="CHECKPOINT_ROOT_MISMATCH",
                message="Chain tip does not match checkpoint chain_root",
            )
        )
    if entry_count != len(list(entries)):
        merged.append(
            VerifyIssue(
                code="CHECKPOINT_COUNT_MISMATCH",
                message="entry_count does not match provided entries",
            )
        )
    return ChainVerifyResult(
        ok=not merged,
        issues=tuple(merged),
        tip_hash=covered.tip_hash,
        from_seq=from_seq,
        to_seq=to_seq,
    )
