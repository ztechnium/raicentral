"""Runtime events worker: approval expiry, webhooks, audit sealing, SIEM export and
periodic maintenance."""

from __future__ import annotations

import argparse
import logging
import time
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.approval.service import ApprovalService
from rai_gateway.core.config import settings
from rai_gateway.core.database import SessionLocal
from rai_gateway.core.tenant_scope import (
    scope_for_tenant,
    tenant_scope,
    tenant_scopes,
)
from rai_gateway.models.events import EventOutbox
from rai_gateway.workers.maintenance import run_maintenance

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def claim_outbox_rows(db: Session, *, limit: int = 50) -> list[EventOutbox]:
    now = _utcnow()
    query = (
        db.query(EventOutbox)
        .filter(
            EventOutbox.processed_at.is_(None),
            EventOutbox.available_at <= now,
        )
        .order_by(EventOutbox.available_at.asc())
        .limit(limit)
    )
    try:
        return query.with_for_update(skip_locked=True).all()
    except Exception:  # noqa: BLE001
        return query.all()


def process_outbox_to_webhooks(db: Session, *, limit: int = 50) -> int:
    """Bridge outbox rows into WebhookDelivery records, then attempt delivery."""
    if not getattr(settings, "approval_webhooks_enabled", True):
        return 0

    from rai_gateway.sdk.webhooks import WebhookService

    rows = claim_outbox_rows(db, limit=limit)
    if not rows:
        return 0

    from rai_gateway.alert_integrations import AlertIntegrationService

    webhook = WebhookService(db)
    integrations = AlertIntegrationService(db)
    processed = 0
    for row in rows:
        try:
            payload = row.payload if isinstance(row.payload, dict) else {}
            event_id = str(row.id)
            with tenant_scope(db, scope_for_tenant(db, row.tenant_id)):
                webhook.enqueue(
                    event_type=row.event_type,
                    payload=payload,
                    event_id=event_id,
                )
                integrations.broadcast(
                    event_type=row.event_type,
                    payload=payload,
                    event_id=event_id,
                )
            row.processed_at = _utcnow()
            row.last_error = None
            processed += 1
        except Exception as exc:  # noqa: BLE001 — worker must continue
            row.attempt_count = int(row.attempt_count or 0) + 1
            row.last_error = str(exc)[:2000]
            # Retry later
            from datetime import timedelta

            delay = min(3600, 30 * (2 ** min(row.attempt_count, 6)))
            row.available_at = _utcnow() + timedelta(seconds=delay)
    db.commit()

    # Deliver pending webhook rows (notification only; never affects approval state)
    webhook.process_pending(limit=limit)
    db.commit()
    return processed


def process_siem_export_outbox(db: Session, *, limit: int = 50) -> int:
    """Deliver pending signed SIEM export outbox rows (RAI-WP12)."""
    from rai_gateway.siem_export.service import SiemExportService

    stats = SiemExportService(db).process_outbox(limit=limit)
    db.commit()
    return int(stats.get("delivered", 0))


def seal_audit_trail(db: Session, *, limit: int = 200) -> int:
    """Append new decisions, executions and admin actions to the audit chain."""
    from rai_gateway.audit_integrity.sealing import AuditSealer

    try:
        sealed = AuditSealer(db).seal_pending(limit=limit)
        db.commit()
        return sealed
    except Exception:  # noqa: BLE001 — retried next pass; must not stop the worker
        db.rollback()
        logger.exception("Audit sealing failed")
        return 0


def process_risk_review_outbox(db: Session, *, limit: int = 100) -> int:
    """Reconcile the risk -> reassessment bridge (retries rows that failed inline)."""
    from rai_gateway.risk_intelligence.review_bridge import RiskReviewBridge

    stats = RiskReviewBridge(db).process_pending(limit=limit)
    db.commit()
    return int(stats.get("processed", 0))


_PROJECTOR_LOCK_ID = 7_204_113_550_917_002


def _unprojected_receipt_ids(db: Session, *, limit: int = 100) -> list[UUID]:
    from sqlalchemy import String, cast, exists

    from rai_gateway.models.evidence import EvidenceEvent
    from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt

    attempt_ref = "receipt:" + cast(RuntimeEnforcementReceipt.id, String) + ":attempt"
    rows: list[tuple[UUID]] = (
        db.query(RuntimeEnforcementReceipt.id)
        .filter(
            RuntimeEnforcementReceipt.decision_finalized_at.isnot(None),
            ~exists().where(EvidenceEvent.source_reference == attempt_ref),
        )
        .order_by(RuntimeEnforcementReceipt.decision_finalized_at.asc())
        .limit(limit)
        .all()
    )
    return [row[0] for row in rows]


def project_unprojected_receipts(db: Session, *, limit: int = 100) -> int:
    """Project finalized receipts skipped by ``outbox_worker`` mode (idempotent).

    Uses a PostgreSQL advisory lock so only one worker replica projects at a time;
    commits per receipt so one bad row never blocks the rest of the batch.
    """
    from sqlalchemy import text

    from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService

    lock_engine = db.get_bind().engine.execution_options(isolation_level="AUTOCOMMIT")
    with lock_engine.connect() as conn:
        acquired = bool(
            conn.execute(
                text("SELECT pg_try_advisory_lock(:id)"), {"id": _PROJECTOR_LOCK_ID}
            ).scalar()
        )
        if not acquired:
            return 0
        try:
            projected_total = 0
            for scope in tenant_scopes(db):
                with tenant_scope(db, scope):
                    ids = _unprojected_receipt_ids(db, limit=limit)
                    svc = RuntimeEnforcementService(db)
                    for receipt_id in ids:
                        try:
                            svc.project_gateway_execution(receipt_id)
                            db.commit()
                            projected_total += 1
                        except Exception:  # noqa: BLE001 — keep draining batch
                            db.rollback()
                            logger.exception(
                                "Receipt trajectory projection failed for %s",
                                receipt_id,
                            )
            return projected_total
        finally:
            conn.execute(
                text("SELECT pg_advisory_unlock(:id)"), {"id": _PROJECTOR_LOCK_ID}
            )


def outbox_lag_metrics(db: Session) -> dict[str, object]:
    """Operational lag snapshot for workers & ``rai gateway doctor``."""
    from typing import Any

    from sqlalchemy import String, cast, exists, func

    from rai_gateway.models.evidence import EvidenceEvent
    from rai_gateway.models.risk_intelligence import RiskReviewOutbox
    from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt

    agg_row: Any = (
        db.query(
            func.count(RiskReviewOutbox.id),
            func.min(RiskReviewOutbox.created_at),
        )
        .filter(RiskReviewOutbox.status == "PENDING")
        .one()
    )
    risk_pending_raw, oldest_risk_raw = agg_row
    risk_pending: int = int(risk_pending_raw or 0)
    oldest_risk: datetime | None = oldest_risk_raw
    event_pending = int(
        db.query(func.count(EventOutbox.id))
        .filter(EventOutbox.processed_at.is_(None))
        .scalar()
        or 0
    )
    attempt_ref = "receipt:" + cast(RuntimeEnforcementReceipt.id, String) + ":attempt"
    unprojected = int(
        db.query(func.count(RuntimeEnforcementReceipt.id))
        .filter(
            RuntimeEnforcementReceipt.decision_finalized_at.isnot(None),
            ~exists().where(EvidenceEvent.source_reference == attempt_ref),
        )
        .scalar()
        or 0
    )
    oldest_age_s: float | None = None
    if oldest_risk is not None:
        ts = (
            oldest_risk
            if oldest_risk.tzinfo is not None
            else oldest_risk.replace(tzinfo=timezone.utc)
        )
        oldest_age_s = round((_utcnow() - ts).total_seconds(), 2)
    return {
        "risk_review_outbox_pending": int(risk_pending or 0),
        "event_outbox_pending": event_pending,
        "unprojected_receipts_count": unprojected,
        "oldest_risk_outbox_age_seconds": oldest_age_s,
    }


def run_once(db: Session | None = None) -> dict[str, int]:
    own_session = db is None
    session = db or SessionLocal()
    try:
        expired = 0
        for scope in tenant_scopes(session):
            with tenant_scope(session, scope):
                expired += ApprovalService(session).expire_due_approvals(limit=100)
        outbox = process_outbox_to_webhooks(session, limit=50)
        sealed = seal_audit_trail(session, limit=200)
        siem = process_siem_export_outbox(session, limit=200)
        risk_review = process_risk_review_outbox(session, limit=100)
        receipts_projected = project_unprojected_receipts(session, limit=100)
        return {
            "expired": expired,
            "outbox_processed": outbox,
            "audit_sealed": sealed,
            "siem_exported": siem,
            "risk_review_processed": risk_review,
            "receipts_projected": receipts_projected,
        }
    finally:
        if own_session:
            session.close()


def run_loop(*, interval_seconds: float = 5.0) -> None:
    next_maintenance = 0.0
    while True:
        if time.monotonic() >= next_maintenance:
            next_maintenance = time.monotonic() + settings.maintenance_interval_seconds
            try:
                done = {k: v for k, v in run_maintenance().items() if v}
                if done:
                    print(f"[maintenance] {done}")
            except Exception:  # noqa: BLE001 — e.g. the database is restarting
                logger.exception("Maintenance pass failed")
        try:
            stats = run_once()
        except Exception:  # noqa: BLE001 — e.g. the database is restarting
            logger.exception("Runtime events pass failed")
            time.sleep(interval_seconds)
            continue
        if stats["expired"] or stats["outbox_processed"] or stats["siem_exported"]:
            print(
                f"[runtime-events] expired={stats['expired']} "
                f"outbox={stats['outbox_processed']} "
                f"sealed={stats['audit_sealed']} "
                f"siem={stats['siem_exported']}"
            )
        time.sleep(interval_seconds)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RaiCentral runtime events worker")
    parser.add_argument(
        "command",
        nargs="?",
        default="runtime-events",
        choices=["runtime-events"],
    )
    parser.add_argument("--once", action="store_true", help="Run a single pass")
    parser.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="Loop interval seconds (default 5)",
    )
    args = parser.parse_args(argv)
    if args.once:
        stats = {**run_once(), **run_maintenance()}
        print(stats)
        return 0
    run_loop(interval_seconds=args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
