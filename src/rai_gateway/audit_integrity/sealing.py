"""Seal runtime decisions and admin actions into the tamper-evident audit chain.

The request path writes receipts and admin audit rows as before. The runtime-events
worker copies each new one into the hash chain, queues it for SIEM export and signs a
checkpoint regularly. Sealing outside the request keeps the single-writer chain from
serializing every agent action. The cost is a short window (one worker pass) before a
new row is protected.

Entries carry identifiers, decisions and digests, never prompt or tool content.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from rai_gateway.audit_integrity.canonical import GENESIS_HASH
from rai_gateway.audit_integrity.service import AuditIntegrityService
from rai_gateway.audit_integrity.signing import resolve_hmac_key
from rai_gateway.audit_integrity.verifier import verify_chain
from rai_gateway.models.audit_integrity import AuditCheckpoint, AuditTrailEntry
from rai_gateway.models.database import AdminAudit
from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt

logger = logging.getLogger(__name__)

# Any constant works; it only has to be the same for every writer of the chain.
_CHAIN_LOCK = 7_241_100_311
CHECKPOINT_EVERY = 500
CHECKPOINT_MAX_AGE = timedelta(hours=1)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _str(value: Any) -> str | None:
    return str(value) if value is not None else None


def _signing_available() -> bool:
    try:
        resolve_hmac_key()
    except RuntimeError:
        return False
    return True


class AuditSealer:
    def __init__(self, db: Session) -> None:
        self._db = db
        self._audit = AuditIntegrityService(db)
        self._signing = _signing_available()

    def seal_pending(self, *, limit: int = 200) -> int:
        """Seal up to ``limit`` rows of each kind. The caller commits."""
        # One writer at a time; another worker replica simply skips this pass.
        if not self._db.execute(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _CHAIN_LOCK}
        ).scalar():
            return 0
        if not self._signing:
            logger.warning(
                "AUDIT_INTEGRITY_HMAC_KEY is not set: audit entries are chained but "
                "not signed, and are not exported to SIEM"
            )
        receipt = RuntimeEnforcementReceipt
        sealed = self._seal(
            self._db.query(receipt)
            .filter(
                receipt.decision_sealed_at.is_(None),
                receipt.decision_finalized_at.isnot(None),
            )
            .order_by(receipt.decision_finalized_at),
            _decision_entry,
            "decision_sealed_at",
            limit,
        )
        sealed += self._seal(
            self._db.query(receipt)
            .filter(
                receipt.execution_sealed_at.is_(None),
                receipt.completed_at.isnot(None),
                receipt.execution_attempted.is_(True),
            )
            .order_by(receipt.completed_at),
            _execution_entry,
            "execution_sealed_at",
            limit,
        )
        sealed += self._seal(
            self._db.query(AdminAudit)
            .filter(AdminAudit.sealed_at.is_(None))
            .order_by(AdminAudit.created_at),
            _admin_entry,
            "sealed_at",
            limit,
        )
        if self._signing:
            self._checkpoint_if_due()
        return sealed

    def _seal(
        self,
        query: Any,
        build: Callable[[Any], dict[str, Any]],
        marker: str,
        limit: int,
    ) -> int:
        from rai_gateway.siem_export.service import SiemExportService

        rows = query.limit(limit).with_for_update(skip_locked=True).all()
        exporter = SiemExportService(self._db) if self._signing else None
        for row in rows:
            entry = self._audit.append(**build(row))
            if exporter is not None:
                exporter.enqueue_from_audit_entry(entry)
            setattr(row, marker, _utcnow())
        self._db.flush()
        return len(rows)

    def _checkpoint_if_due(self) -> None:
        tip, _ = self._audit._tip()
        last = (
            self._db.query(AuditCheckpoint)
            .order_by(AuditCheckpoint.to_seq.desc())
            .first()
        )
        covered = int(last.to_seq) if last else 0
        if tip <= covered:
            return
        stale = last is None or _utcnow() - last.signed_at >= CHECKPOINT_MAX_AGE
        if stale or tip - covered >= CHECKPOINT_EVERY:
            try:
                self._audit.create_checkpoint(from_seq=covered + 1, to_seq=tip)
            except ValueError:
                # The chain no longer verifies. Keep sealing; /verify reports it.
                logger.critical("Audit chain verification failed; not signing it")


def _decision_entry(r: RuntimeEnforcementReceipt) -> dict[str, Any]:
    return {
        "event_type": "runtime.decision",
        "occurred_at": r.decision_finalized_at,
        "actor": f"runtime_identity:{r.runtime_identity_id}",
        "resource_ref": f"receipt:{r.id}",
        "payload": {
            "receipt_id": str(r.id),
            "decision": r.enforcement_decision,
            "reason_code": r.reason_code,
            "policy_effect": r.policy_effect,
            "matched_rule_ids": r.matched_rule_ids or [],
            "decision_digest": r.decision_digest,
            "action_digest": r.action_digest,
            "integration_type": r.integration_type,
            "ai_system_id": _str(r.ai_system_id),
            "agent_id": _str(r.agent_id),
            "agent_version_id": _str(r.agent_version_id),
            "delegation_id": _str(r.delegation_id),
            "tool_id": _str(r.tool_id),
            "approval_request_id": _str(r.approval_request_id),
            "correlation_id": r.correlation_id,
            "trace_id": r.trace_id,
        },
    }


def _execution_entry(r: RuntimeEnforcementReceipt) -> dict[str, Any]:
    return {
        "event_type": "runtime.execution",
        "occurred_at": r.completed_at,
        "actor": f"runtime_identity:{r.runtime_identity_id}",
        "resource_ref": f"receipt:{r.id}",
        "payload": {
            "receipt_id": str(r.id),
            "execution_status": r.execution_status,
            "execution_source": r.execution_source,
            "duration_ms": r.duration_ms,
            "action_digest": r.action_digest,
            "correlation_id": r.correlation_id,
            "trace_id": r.trace_id,
        },
    }


def _admin_entry(r: AdminAudit) -> dict[str, Any]:
    return {
        "event_type": "admin.action",
        "occurred_at": r.created_at,
        "actor": (r.actor_user_id or "")[:255],
        "resource_ref": f"admin_audit:{r.admin_event_id}",
        "payload": {
            "admin_event_id": str(r.admin_event_id),
            "action": r.action,
            "actor_role": r.actor_role,
            "target": r.target,
            "reason": r.reason,
            "trace_id": r.trace_id,
        },
    }


def verify_recent(db: Session, *, limit: int = 5000) -> dict[str, Any]:
    """Verify the newest ``limit`` entries and every checkpoint inside that range."""
    service = AuditIntegrityService(db)
    tip, _ = service._tip()
    start = max(1, tip - limit + 1)
    entries = service.list_entries(from_seq=start) if tip else []
    expected_prev = GENESIS_HASH
    if start > 1:
        expected_prev = (
            db.query(AuditTrailEntry.entry_hash)
            .filter(AuditTrailEntry.seq == start - 1)
            .scalar()
        )
    result = verify_chain(
        entries, expected_prev_hash=expected_prev, expected_from_seq=start
    )
    issues = [
        {"code": i.code, "message": i.message, "seq": i.seq} for i in result.issues
    ]
    last = db.query(AuditCheckpoint).order_by(AuditCheckpoint.to_seq.desc()).first()
    signed = 0
    if _signing_available():
        # Includes checkpoints past the tip: they prove that newer entries were removed.
        for checkpoint in (
            db.query(AuditCheckpoint).filter(AuditCheckpoint.from_seq >= start).all()
        ):
            signed += 1
            checked = service.verify_against_checkpoint(checkpoint)
            issues.extend(
                {"code": i.code, "message": i.message, "seq": i.seq}
                for i in checked.issues
            )
    receipt = RuntimeEnforcementReceipt
    pending = (
        db.query(receipt.id)
        .filter(
            receipt.decision_sealed_at.is_(None),
            receipt.decision_finalized_at.isnot(None),
        )
        .count()
        + db.query(AdminAudit.admin_event_id)
        .filter(AdminAudit.sealed_at.is_(None))
        .count()
    )
    return {
        "ok": not issues,
        "entries": tip,
        "verified_from_seq": start if tip else None,
        "verified_to_seq": tip or None,
        "checkpoints_verified": signed,
        "last_checkpoint_seq": int(last.to_seq) if last else None,
        "last_checkpoint_at": last.signed_at.isoformat() if last else None,
        "signing_configured": _signing_available(),
        "pending": pending,
        "issues": issues[:50],
    }
