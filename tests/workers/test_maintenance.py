"""Scheduled maintenance: due work happens without anyone calling the API."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from rai_gateway.core.config import settings
from rai_gateway.evidence.domain import EvidenceEventType, EvidenceSourceType
from rai_gateway.evidence.service import TrajectoryService
from rai_gateway.models.database import AdminAudit
from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.models.governance import (
    GovernanceException,
    GovernanceReview,
    PeriodicReviewSchedule,
)
from rai_gateway.models.portfolio import PortfolioReport, PortfolioReportSchedule
from rai_gateway.models.prompt_capture import PromptCaptureRecord
from rai_gateway.models.risk_intelligence import RuntimeRiskFinding
from rai_gateway.workers import maintenance, runtime_events
from rai_gateway.workers.maintenance import ACTOR, run_maintenance
from runtime_enforcement_fixtures import *  # noqa: F403

NOW = datetime.now(timezone.utc)
PAST = NOW - timedelta(days=200)


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.setattr(settings, "anomaly_detection_enabled", True)
    monkeypatch.setattr(settings, "retention_purge_enabled", False)


def _trajectory(db, stack, *, old=False, events=1, event_type=None):
    svc = TrajectoryService(db)
    ref = uuid.uuid4().hex
    trajectory = svc.get_or_create_trajectory(
        ai_system_id=stack["system"].id,
        agent_id=stack["agent"].id,
        agent_version_id=stack["version"].id,
        runtime_identity_id=stack["identity"].id,
        conversation_id=f"conv-{ref}",
        correlation_id=f"corr-{ref}",
    )
    for i in range(events):
        svc.append_event(
            trajectory,
            event_type=event_type or EvidenceEventType.SESSION_STARTED.value,
            source_type=EvidenceSourceType.RAI_AUTHORITATIVE.value,
            source_reference=f"{ref}:{i}",
            payload={"prompt": "stored text"},
        )
    if old:
        trajectory.started_at = trajectory.last_event_at = PAST
        trajectory.eligible_for_purge_at = PAST + timedelta(days=90)
    db.commit()
    return trajectory


def _prompt(db, trajectory):
    event = (
        db.query(EvidenceEvent)
        .filter(EvidenceEvent.trajectory_id == trajectory.id)
        .first()
    )
    record = PromptCaptureRecord(
        evidence_event_id=event.id,
        trajectory_id=trajectory.id,
        eligible_for_purge_at=PAST,
    )
    db.add(record)
    db.commit()
    return record


def _exception(db, stack, valid_until):
    row = GovernanceException(
        ai_system_id=stack["system"].id,
        business_justification="test",
        requester="tester",
        status="APPROVED",
        valid_until=valid_until,
    )
    db.add(row)
    db.commit()
    return row


def _schedule(db, stack, due):
    row = PeriodicReviewSchedule(
        ai_system_id=stack["system"].id, next_due_at=due, created_by="tester"
    )
    db.add(row)
    db.commit()
    return row


def _reviews(db, stack):
    return (
        db.query(GovernanceReview)
        .filter(
            GovernanceReview.ai_system_id == stack["system"].id,
            GovernanceReview.review_type == "PERIODIC",
        )
        .count()
    )


def _findings(db, stack):
    return (
        db.query(RuntimeRiskFinding)
        .filter(
            RuntimeRiskFinding.ai_system_id == stack["system"].id,
            RuntimeRiskFinding.category == "behavior_anomaly",
        )
        .all()
    )


def test_only_exceptions_past_their_end_date_expire(db_session, runtime_stack):
    ended = _exception(db_session, runtime_stack, NOW - timedelta(days=1))
    current = _exception(db_session, runtime_stack, NOW + timedelta(days=1))
    run_maintenance(db_session)
    db_session.refresh(ended)
    db_session.refresh(current)
    assert (ended.status, current.status) == ("EXPIRED", "APPROVED")
    audit = db_session.query(AdminAudit).filter(
        AdminAudit.action == "governance.exception.expired",
        AdminAudit.actor_user_id == ACTOR,
    )
    assert str(ended.id) in {row.target["exception_id"] for row in audit}


def test_due_review_opens_once(db_session, runtime_stack):
    schedule = _schedule(db_session, runtime_stack, NOW - timedelta(days=1))
    run_maintenance(db_session)
    run_maintenance(db_session)
    db_session.refresh(schedule)
    assert _reviews(db_session, runtime_stack) == 1
    assert schedule.next_due_at > NOW


def test_no_review_before_the_date_or_for_a_retired_system(db_session, runtime_stack):
    schedule = _schedule(db_session, runtime_stack, NOW + timedelta(days=1))
    run_maintenance(db_session)
    assert _reviews(db_session, runtime_stack) == 0
    schedule.next_due_at = NOW - timedelta(days=1)
    runtime_stack["system"].status = "RETIRED"
    db_session.commit()
    run_maintenance(db_session)
    assert _reviews(db_session, runtime_stack) == 0


def test_denied_actions_open_one_finding(db_session, runtime_stack):
    _trajectory(
        db_session,
        runtime_stack,
        events=12,
        event_type=EvidenceEventType.ACTION_DENIED.value,
    )
    run_maintenance(db_session)
    rules = [f.explanation["rule_id"] for f in _findings(db_session, runtime_stack)]
    assert "behavior.action.deny_frequency" in rules
    # Closing a finding must not reopen it from the same events.
    for finding in _findings(db_session, runtime_stack):
        finding.status = "RESOLVED"
    db_session.commit()
    run_maintenance(db_session)
    assert len(_findings(db_session, runtime_stack)) == len(rules)


def test_quiet_system_and_disabled_detection_open_nothing(
    db_session, runtime_stack, monkeypatch
):
    _trajectory(db_session, runtime_stack)
    run_maintenance(db_session)
    assert _findings(db_session, runtime_stack) == []
    _trajectory(
        db_session,
        runtime_stack,
        events=12,
        event_type=EvidenceEventType.ACTION_DENIED.value,
    )
    monkeypatch.setattr(settings, "anomaly_detection_enabled", False)
    assert "anomalies_opened" not in run_maintenance(db_session)
    assert _findings(db_session, runtime_stack) == []


def test_nothing_is_deleted_unless_purge_is_enabled(db_session, runtime_stack):
    trajectory = _trajectory(db_session, runtime_stack, old=True)
    stats = run_maintenance(db_session)
    assert "trajectories_purged" not in stats
    assert db_session.get(RuntimeTrajectory, trajectory.id) is not None


def test_purge_removes_expired_evidence_and_keeps_findings(
    db_session, runtime_stack, monkeypatch
):
    monkeypatch.setattr(settings, "retention_purge_enabled", True)
    trajectory = _trajectory(db_session, runtime_stack, old=True)
    _prompt(db_session, trajectory)
    finding = RuntimeRiskFinding(
        trajectory_id=trajectory.id,
        ai_system_id=runtime_stack["system"].id,
        finding_type="TEST",
        title="kept",
        description="kept",
        severity="LOW",
    )
    db_session.add(finding)
    db_session.commit()
    trajectory_id, finding_id = trajectory.id, finding.id

    run_maintenance(db_session)
    db_session.expire_all()

    assert db_session.get(RuntimeTrajectory, trajectory_id) is None
    kept = db_session.get(RuntimeRiskFinding, finding_id)
    assert kept is not None and kept.trajectory_id is None
    audit = db_session.query(AdminAudit).filter(AdminAudit.action == "evidence.purged")
    assert str(trajectory_id) in {row.target["trajectory_id"] for row in audit}


def test_purge_spares_legal_holds_and_active_trajectories(
    db_session, runtime_stack, monkeypatch
):
    monkeypatch.setattr(settings, "retention_purge_enabled", True)
    held = _trajectory(db_session, runtime_stack, old=True)
    held.legal_hold = True
    held_prompt = _prompt(db_session, held)
    # Started long ago, used today: the stored date alone would delete it.
    active = _trajectory(db_session, runtime_stack, old=True)
    active.last_event_at = NOW
    db_session.commit()

    run_maintenance(db_session)
    db_session.expire_all()

    assert db_session.get(RuntimeTrajectory, held.id) is not None
    assert db_session.get(PromptCaptureRecord, held_prompt.id).content_purged_at is None
    assert db_session.get(RuntimeTrajectory, active.id).eligible_for_purge_at > NOW


def test_prompt_text_goes_and_its_record_stays(db_session, runtime_stack, monkeypatch):
    monkeypatch.setattr(settings, "retention_purge_enabled", True)
    record = _prompt(db_session, _trajectory(db_session, runtime_stack))
    run_maintenance(db_session)
    db_session.expire_all()
    record = db_session.get(PromptCaptureRecord, record.id)
    assert record.content_purged_at is not None
    event = db_session.get(EvidenceEvent, record.evidence_event_id)
    assert "stored text" not in str(event.payload)


def test_a_failing_task_does_not_stop_the_others(
    db_session, runtime_stack, monkeypatch
):
    def broken(db):
        db.execute(text("SELECT * FROM table_that_does_not_exist"))

    monkeypatch.setattr(maintenance, "expire_exceptions", broken)
    _schedule(db_session, runtime_stack, NOW - timedelta(days=1))
    stats = run_maintenance(db_session)
    assert "exceptions_expired" not in stats
    assert _reviews(db_session, runtime_stack) == 1


def test_second_worker_skips_while_the_first_is_running(db_session, runtime_stack):
    _schedule(db_session, runtime_stack, NOW - timedelta(days=1))
    with maintenance._single_worker(db_session) as acquired:
        assert acquired
        assert run_maintenance(db_session) == {}
    assert _reviews(db_session, runtime_stack) == 0
    assert run_maintenance(db_session)["reviews_opened"] >= 1


def test_loop_runs_maintenance_on_its_own_interval(monkeypatch):
    clock = {"now": 1000.0}
    calls = {"maintenance": 0, "events": 0}

    def fake_sleep(seconds):
        clock["now"] += seconds
        if calls["events"] == 10:
            raise KeyboardInterrupt

    def fake_maintenance():
        calls["maintenance"] += 1
        raise RuntimeError("database is restarting")

    def fake_once():
        calls["events"] += 1
        raise RuntimeError("not under test")

    monkeypatch.setattr(settings, "maintenance_interval_seconds", 25.0)
    monkeypatch.setattr(runtime_events.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(runtime_events.time, "sleep", fake_sleep)
    monkeypatch.setattr(runtime_events, "run_maintenance", fake_maintenance)
    monkeypatch.setattr(runtime_events, "run_once", fake_once)
    with pytest.raises(KeyboardInterrupt):
        runtime_events.run_loop(interval_seconds=5.0)
    assert calls == {"maintenance": 2, "events": 10}


def test_due_report_schedule_generates_one_report(db_session):
    db_session.query(PortfolioReportSchedule).delete()
    due = PortfolioReportSchedule(
        cadence="WEEKLY", next_run_at=NOW - timedelta(days=30), created_by="tester"
    )
    later = PortfolioReportSchedule(
        cadence="MONTHLY", next_run_at=NOW + timedelta(days=1), created_by="tester"
    )
    off = PortfolioReportSchedule(
        cadence="QUARTERLY", next_run_at=PAST, enabled=False, created_by="tester"
    )
    db_session.add_all([due, later, off])
    db_session.commit()
    assert run_maintenance(db_session)["reports_generated"] == 1
    assert run_maintenance(db_session)["reports_generated"] == 0
    db_session.expire_all()
    report = db_session.get(PortfolioReport, due.last_report_id)
    assert report.generated_by == ACTOR
    assert due.next_run_at > NOW + timedelta(days=6)
    assert later.last_run_at is None and off.last_run_at is None
    db_session.query(PortfolioReportSchedule).delete()
    db_session.commit()
