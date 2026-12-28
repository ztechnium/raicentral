"""Periodic maintenance: work that is due because time passed, not because of a request.

Runs inside ``rai-worker runtime-events``. Each task is independent: one that fails is
logged and retried on the next pass, and never stops the others.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from rai_gateway.core.config import settings
from rai_gateway.core.database import SessionLocal
from rai_gateway.core.tenant_scope import tenant_scope, tenant_scopes
from rai_gateway.models.database import AdminAudit
from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.models.prompt_capture import PromptCaptureRecord
from rai_gateway.models.risk_intelligence import RuntimeRiskFinding

logger = logging.getLogger(__name__)

ACTOR = "system:maintenance"
PURGE_BATCH = 100
# Any fixed number: workers that share a database must agree on it.
_LOCK_ID = 7_204_113_550_917_001


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db: Session, action: str, target: dict[str, Any]) -> None:
    db.add(
        AdminAudit(
            trace_id=uuid.uuid4().hex,
            actor_user_id=ACTOR,
            actor_role="system",
            action=action,
            target=target,
            reason="SCHEDULED_MAINTENANCE",
        )
    )


@contextmanager
def _single_worker(db: Session) -> Iterator[bool]:
    """Only one worker runs maintenance at a time.

    The lock lives on its own connection because the tasks commit as they go.
    PostgreSQL releases it if the worker dies.
    """
    engine = db.get_bind().engine.execution_options(isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        acquired = bool(
            conn.execute(
                text("SELECT pg_try_advisory_lock(:id)"), {"id": _LOCK_ID}
            ).scalar()
        )
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": _LOCK_ID})


def expire_exceptions(db: Session) -> int:
    """Move approved governance exceptions past their end date to EXPIRED."""
    from rai_gateway.governance.service import GovernanceService

    expired = GovernanceService(db).expire_exceptions()
    for row in expired:
        _audit(db, "governance.exception.expired", {"exception_id": str(row["id"])})
    db.commit()
    return len(expired)


def open_periodic_reviews(db: Session) -> int:
    """Open a governance review for every AI system whose review date has passed."""
    from rai_gateway.governance.service import GovernanceService

    return len(GovernanceService(db).process_due_periodic_reviews(actor=ACTOR))


def generate_reports(db: Session) -> int:
    """Generate the portfolio reports whose schedule is due."""
    from rai_gateway.portfolio.service import PortfolioService

    return PortfolioService(db).run_due_schedules(actor=ACTOR)


def evaluate_anomalies(db: Session) -> int:
    """Run the anomaly rules for each AI system with recent activity."""
    from rai_gateway.risk_intelligence.behavior_anomalies import BEHAVIOR_ANOMALY_RULES
    from rai_gateway.risk_intelligence.service import RiskIntelligenceService

    now = _utcnow()
    longest = max(rule.window_seconds for rule in BEHAVIOR_ANOMALY_RULES)
    systems = (
        db.query(RuntimeTrajectory.ai_system_id)
        .join(EvidenceEvent, EvidenceEvent.trajectory_id == RuntimeTrajectory.id)
        .filter(
            RuntimeTrajectory.ai_system_id.isnot(None),
            EvidenceEvent.occurred_at >= now - timedelta(seconds=longest),
        )
        .distinct()
        .all()
    )
    opened = 0
    for (system_id,) in systems:
        try:
            # The events behind a finding stay in the window after somebody closes it.
            # Wait for the window to pass before reporting the same thing again.
            recent = (
                db.query(RuntimeRiskFinding)
                .filter(
                    RuntimeRiskFinding.ai_system_id == system_id,
                    RuntimeRiskFinding.category == "behavior_anomaly",
                    RuntimeRiskFinding.created_at >= now - timedelta(seconds=longest),
                )
                .all()
            )
            last_seen: dict[str, datetime] = {}
            for finding in recent:
                rule_id = (finding.explanation or {}).get("rule_id")
                if rule_id:
                    last_seen[rule_id] = max(
                        finding.created_at, last_seen.get(rule_id, finding.created_at)
                    )
            due = [
                rule.rule_id
                for rule in BEHAVIOR_ANOMALY_RULES
                if rule.rule_id not in last_seen
                or last_seen[rule.rule_id]
                <= now - timedelta(seconds=rule.window_seconds)
            ]
            if not due:
                continue
            result = RiskIntelligenceService(db).evaluate_anomaly_rules(
                ai_system_id=system_id, rule_ids=due
            )
            opened += len(result["findings"])
        except Exception:  # noqa: BLE001 — one system must not hide the others
            db.rollback()
            logger.exception("Anomaly evaluation failed for AI system %s", system_id)
    return opened


def purge_prompt_content(db: Session) -> int:
    """Remove stored prompt text past its retention date. Metadata stays."""
    from rai_gateway.prompt_capture.retention import PromptCaptureRetentionService

    service = PromptCaptureRetentionService(db)
    purged = 0
    ids = [r.id for r in service.list_eligible_for_purge(limit=PURGE_BATCH)]
    for record_id in ids:
        try:
            # Locked, so a legal hold cannot be placed between the check and the purge.
            db.query(RuntimeTrajectory).filter(
                RuntimeTrajectory.id
                == db.query(PromptCaptureRecord.trajectory_id)
                .filter(PromptCaptureRecord.id == record_id)
                .scalar_subquery()
            ).with_for_update().populate_existing().one_or_none()
            service.purge_content(record_id, actor=ACTOR)
            _audit(db, "prompt_capture.content.purged", {"record_id": str(record_id)})
            db.commit()
            purged += 1
        except Exception:  # noqa: BLE001 — retried next pass
            db.rollback()
            logger.exception("Prompt content purge failed for %s", record_id)
    return purged


def purge_trajectories(db: Session) -> int:
    """Delete evidence trajectories past their retention date, except legal holds."""
    from rai_gateway.evidence.retention import EvidenceRetentionService

    service = EvidenceRetentionService(db)
    purged = 0
    ids = [t.id for t in service.list_eligible_for_purge(limit=PURGE_BATCH)]
    for trajectory_id in ids:
        try:
            # Locked, so a legal hold cannot be placed between the check and the delete.
            trajectory = (
                db.query(RuntimeTrajectory)
                .filter(RuntimeTrajectory.id == trajectory_id)
                .with_for_update()
                .populate_existing()
                .one_or_none()
            )
            if trajectory is None or not service.is_purge_eligible(trajectory)[0]:
                db.commit()
                continue
            _audit(db, "evidence.purged", {"trajectory_id": str(trajectory_id)})
            service.purge_trajectory(
                trajectory_id, actor=ACTOR, reason="RETENTION_EXPIRED"
            )
            purged += 1
        except Exception:  # noqa: BLE001 — retried next pass
            db.rollback()
            logger.exception("Evidence purge failed for %s", trajectory_id)
    return purged


def run_maintenance(db: Session | None = None) -> dict[str, int]:
    """Run every due task once. Empty when another worker is already doing it."""
    tasks = {
        "exceptions_expired": expire_exceptions,
        "reviews_opened": open_periodic_reviews,
        "reports_generated": generate_reports,
    }
    if settings.anomaly_detection_enabled:
        tasks["anomalies_opened"] = evaluate_anomalies
    if settings.retention_purge_enabled:
        tasks["prompts_purged"] = purge_prompt_content
        tasks["trajectories_purged"] = purge_trajectories

    own_session = db is None
    session = db or SessionLocal()
    stats: dict[str, int] = {}
    try:
        with _single_worker(session) as acquired:
            if not acquired:
                return stats
            for name, task in tasks.items():
                for scope in tenant_scopes(session):
                    try:
                        with tenant_scope(session, scope):
                            stats[name] = stats.get(name, 0) + task(session)
                    except Exception:  # noqa: BLE001 — retried next pass
                        session.rollback()
                        logger.exception("Maintenance task failed: %s", name)
        return stats
    finally:
        if own_session:
            session.close()
