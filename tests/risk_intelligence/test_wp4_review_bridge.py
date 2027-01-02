"""WP4: windowed score, outbox bridge, reassessment triggers, start-reassessment."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from rai_gateway.evaluations.readiness import set_policy
from rai_gateway.models.evaluations import AssuranceRecord, ReassessmentTrigger
from rai_gateway.models.risk_intelligence import (
    RiskReviewOutbox,
)
from rai_gateway.registry.service import RegistryService
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
from rai_gateway.risk_intelligence.review_bridge import (
    RiskReviewBridge,
    enqueue,
    version_risk_summary,
)
from rai_gateway.risk_intelligence.risk_state import RiskStateService
from rai_gateway.risk_intelligence.windowed_score import (
    compute_recent_score,
    recent_version_score,
)

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


# ---- pure windowed score (TEST-19) ----------------------------------------
def _sig(sev, when, sid=None, st="X"):
    return NS(id=sid or uuid.uuid4(), severity=sev, occurred_at=when, signal_type=st)


def test_window_boundaries_dedupe_and_cap():
    start, end = NOW - timedelta(days=30), NOW
    inside = _sig("HIGH", start)  # start inclusive
    at_end = _sig("HIGH", end)  # end exclusive
    before = _sig("CRITICAL", start - timedelta(seconds=1))
    dup = _sig("HIGH", start + timedelta(days=1), sid=inside.id)
    r = compute_recent_score(
        [inside, at_end, before, dup], window_start=start, window_end=end
    )
    assert r["signal_count"] == 1 and r["score"] == 30 and r["level"] == "MEDIUM"
    big = [_sig("CRITICAL", start + timedelta(hours=i)) for i in range(5)]
    r2 = compute_recent_score(big, window_start=start, window_end=end)
    assert r2["score"] == 100 and r2["level"] == "CRITICAL"
    assert r2["formula_revision"] == "wp4.recent.v1"


def test_replay_and_order_are_deterministic():
    start, end = NOW - timedelta(days=30), NOW
    sigs = [_sig("MEDIUM", start + timedelta(days=i)) for i in range(4)]
    a = compute_recent_score(sigs, window_start=start, window_end=end)
    b = compute_recent_score(
        list(reversed(sigs)) + sigs, window_start=start, window_end=end
    )
    assert a == b


def test_naive_datetimes_treated_as_utc():
    start, end = NOW - timedelta(days=1), NOW
    r = compute_recent_score(
        [_sig("LOW", (NOW - timedelta(hours=1)).replace(tzinfo=None))],
        window_start=start,
        window_end=end,
    )
    assert r["signal_count"] == 1


# ---- DB-backed --------------------------------------------------------------
@pytest.fixture()
def stack(db_session, test_organization):
    reg = RegistryService(db_session)
    system = reg.create_ai_system(
        system_key=f"wp4-{uuid.uuid4().hex[:8]}", name="S", created_by="t"
    )
    agent = reg.create_agent(
        system.id, agent_key=f"a-{uuid.uuid4().hex[:6]}", name="A", created_by="t"
    )
    v1 = reg.create_agent_version(agent.id, created_by="t", risk_tier="MEDIUM")
    v2 = reg.create_agent_version(agent.id, created_by="t", risk_tier="MEDIUM")
    return reg, system, agent, v1, v2


def _signal(db, system, agent, version, severity="HIGH", when=None):
    repo = RiskIntelligenceRepository(db)
    s = repo.create_signal(
        ai_system_id=system.id,
        agent_id=agent.id,
        agent_version_id=version.id if version else None,
        signal_type="UNSAFE_TOOL_INTENT",
        source_type="RAI_AUTHORITATIVE",
        confidence=1.0,
        severity=severity,
        occurred_at=when or datetime.now(timezone.utc),
    )
    RiskStateService(db).apply_signal(s)
    return s


def _open(db, version_id=None, system_id=None):
    """Always scope: the test database is shared across tests."""
    q = db.query(ReassessmentTrigger).filter(
        ReassessmentTrigger.status.in_(["REQUIRED", "IN_PROGRESS"])
    )
    if version_id:
        q = q.filter(ReassessmentTrigger.agent_version_id == version_id)
    if system_id:
        q = q.filter(ReassessmentTrigger.ai_system_id == system_id)
    return q.all()


def test_signal_threshold_opens_one_evidence_linked_trigger_without_flood(stack):
    reg, system, agent, v1, _ = stack
    db = reg._db
    bridge = RiskReviewBridge(db)
    for _ in range(4):
        _signal(db, system, agent, v1, "HIGH")  # score 120 -> capped 100, CRITICAL
        bridge.process_pending()
    triggers = _open(db, v1.id)
    assert len(triggers) == 1  # no flood
    t = triggers[0]
    assert t.blocking is False and t.source_type.startswith("RISK_")
    assert any(r.startswith("signal:") for r in t.evidence_refs)
    assert t.severity == "CRITICAL"  # escalated in place


def test_duplicate_delivery_is_idempotent(stack):
    reg, system, agent, v1, _ = stack
    db = reg._db
    s = _signal(db, system, agent, v1, "CRITICAL")
    for _ in range(3):  # duplicate enqueue of the same event
        enqueue(
            db,
            event_type="SIGNAL",
            source_id=s.id,
            ai_system_id=system.id,
            agent_version_id=v1.id,
        )
    assert db.query(RiskReviewOutbox).filter_by(source_id=s.id).count() == 1
    RiskReviewBridge(db).process_pending()
    RiskReviewBridge(db).process_pending()  # re-run after DONE: no-op
    assert len(_open(db, v1.id)) == 1


def test_failed_processing_is_retried_not_lost(stack, monkeypatch):
    reg, system, agent, v1, _ = stack
    db = reg._db
    _signal(db, system, agent, v1, "CRITICAL")
    bridge = RiskReviewBridge(db)
    monkeypatch.setattr(
        bridge, "_on_signal", lambda row: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    assert bridge.process_pending()["failed"] >= 1  # shared DB may hold other rows
    row = (
        db.query(RiskReviewOutbox)
        .filter_by(event_type="SIGNAL", status="PENDING")
        .filter(RiskReviewOutbox.last_error.contains("boom"))
        .order_by(RiskReviewOutbox.created_at.desc())
        .first()
    )
    assert row.status == "PENDING" and row.attempts == 1 and "boom" in row.last_error
    assert RiskReviewBridge(db).process_pending()["processed"] >= 1  # recovered
    assert len(_open(db, v1.id)) == 1


def test_approved_assessment_unchanged_and_other_versions_unaffected(stack):
    reg, system, agent, v1, v2 = stack
    db = reg._db
    a = reg.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=v1.id,
        assessed_by="x",
        risk_tier="LOW",
        overall_score=10,
        rationale="r",
    )
    reg.transition_risk_assessment(a.id, "SUBMITTED")
    reg.transition_risk_assessment(a.id, "APPROVED", actor="boss")
    _signal(db, system, agent, v1, "CRITICAL")
    RiskReviewBridge(db).process_pending()
    db.refresh(a)
    assert (a.status, a.risk_tier, a.overall_score) == ("APPROVED", "LOW", 10)
    assert _open(db, v2.id) == []
    summ = version_risk_summary(db, ai_system_id=system.id, agent_version_id=v1.id)
    assert summ["baseline_vs_observed"] == "OBSERVED_ABOVE_BASELINE"
    assert summ["assessment_baseline"]["risk_tier"] == "LOW"
    assert summ["observed_cumulative"]["score_type"] == "OBSERVED_CUMULATIVE"
    assert summ["observed_recent"]["score_type"] == "OBSERVED_RECENT"


def test_unattributed_finding_stays_system_scoped(stack):
    reg, system, agent, v1, v2 = stack
    db = reg._db
    f = RiskIntelligenceRepository(db).create_finding(
        ai_system_id=system.id,
        agent_id=agent.id,
        agent_version_id=None,
        finding_type="X",
        severity="CRITICAL",
        title="no attribution",
        status="OPEN",
    )
    RiskReviewBridge(db).process_pending()
    row = (
        db.query(RiskReviewOutbox).filter_by(event_type="FINDING", source_id=f.id).one()
    )
    assert row.outcome == "UNATTRIBUTED_SYSTEM_SCOPE"
    assert _open(db, system_id=system.id) == []


def test_foreign_version_attribution_is_rejected(stack):
    reg, system, agent, v1, _ = stack
    db = reg._db
    other = reg.create_ai_system(
        system_key=f"o-{uuid.uuid4().hex[:6]}", name="O", created_by="t"
    )
    # signal claims ``other`` system but references system A's version
    s = RiskIntelligenceRepository(db).create_signal(
        ai_system_id=other.id,
        agent_version_id=v1.id,
        signal_type="X",
        source_type="RAI_AUTHORITATIVE",
        confidence=1.0,
        severity="CRITICAL",
        occurred_at=datetime.now(timezone.utc),
    )
    RiskReviewBridge(db).process_pending()
    assert db.query(RiskReviewOutbox).filter_by(source_id=s.id).one().outcome == (
        "UNATTRIBUTED_SYSTEM_SCOPE"
    )
    assert _open(db, system_id=system.id) == []


def _critical_finding(db, system, agent, version):
    return RiskIntelligenceRepository(db).create_finding(
        ai_system_id=system.id,
        agent_id=agent.id,
        agent_version_id=version.id,
        finding_type="X",
        severity="CRITICAL",
        title="crit",
        status="OPEN",
    )


def _valid_assurance(db, system, version):
    r = AssuranceRecord(
        ai_system_id=system.id,
        agent_version_id=version.id,
        environment="PRODUCTION",
        status="VALID",
        created_by="t",
    )
    db.add(r)
    db.commit()
    return r


def test_critical_finding_non_strict_reviews_but_keeps_assurance(stack):
    reg, system, agent, v1, _ = stack
    db = reg._db
    assurance = _valid_assurance(db, system, v1)
    _critical_finding(db, system, agent, v1)
    RiskReviewBridge(db).process_pending()
    (t,) = _open(db, v1.id)
    assert t.blocking is False
    db.refresh(assurance)
    assert assurance.status == "VALID"


def test_critical_finding_strict_blocks_and_invalidates_only_affected_version(stack):
    reg, system, agent, v1, v2 = stack
    db = reg._db
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="pilot",
        actor="g",
    )
    a1, a2 = _valid_assurance(db, system, v1), _valid_assurance(db, system, v2)
    _critical_finding(db, system, agent, v1)
    RiskReviewBridge(db).process_pending()
    (t,) = _open(db, v1.id)
    assert t.blocking is True and t.trigger_type == "BLOCKING_RISK"
    db.refresh(a1), db.refresh(a2)
    assert a1.status == "INVALIDATED" and a2.status == "VALID"
    # strict readiness now denies v1 via the blocking finding / open trigger
    from rai_gateway.evaluations.service import EvaluationService

    r = EvaluationService(db).evaluate_readiness(
        v1.id, "PRODUCTION", include_lifecycle=False
    )
    assert r.eligible is False and {"FINDINGS", "REASSESSMENT"} <= {
        c.code for c in r.blocking_failures
    }


def test_gate_pass_cannot_clear_trigger_while_finding_open(stack):
    from rai_gateway.evaluations.service import EvaluationService

    reg, system, agent, v1, _ = stack
    db = reg._db
    f = _critical_finding(db, system, agent, v1)
    RiskReviewBridge(db).process_pending()
    svc = EvaluationService(db)
    assert svc._complete_open_reassessments(v1.id, reason="gate pass") == []
    assert len(_open(db, v1.id)) == 1
    f.status = "RESOLVED"  # human resolution via the authorized workflow
    db.commit()
    assert len(svc._complete_open_reassessments(v1.id, reason="gate pass")) == 1


def test_new_episode_needs_new_evidence_after_closure(stack):
    reg, system, agent, v1, _ = stack
    db = reg._db
    old = datetime.now(timezone.utc) - timedelta(hours=2)
    _signal(db, system, agent, v1, "CRITICAL", when=old)
    RiskReviewBridge(db).process_pending()
    (t,) = _open(db, v1.id)
    t.status, t.completed_at = (
        "COMPLETED",
        datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db.commit()
    # replay of an older signal does not re-open the review
    _signal(db, system, agent, v1, "CRITICAL", when=old + timedelta(minutes=5))
    RiskReviewBridge(db).process_pending()
    assert _open(db, v1.id) == []
    # genuinely new evidence starts episode 2
    _signal(db, system, agent, v1, "CRITICAL", when=datetime.now(timezone.utc))
    RiskReviewBridge(db).process_pending()
    (t2,) = _open(db, v1.id)
    assert t2.dedupe_key.endswith(":2")


def test_start_reassessment_creates_linked_draft_only_and_is_idempotent(stack):
    reg, system, agent, v1, _ = stack
    db = reg._db
    a = reg.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=v1.id,
        assessed_by="x",
        risk_tier="MEDIUM",
        overall_score=40,
        rationale="r",
    )
    reg.transition_risk_assessment(a.id, "SUBMITTED")
    reg.transition_risk_assessment(a.id, "APPROVED", actor="boss")
    _signal(db, system, agent, v1, "CRITICAL")
    RiskReviewBridge(db).process_pending()
    (t,) = _open(db, v1.id)
    d1 = reg.start_reassessment(v1.id, [t.id], actor="reviewer")
    d2 = reg.start_reassessment(v1.id, [t.id], actor="reviewer")
    assert d1.id == d2.id and d1.status == "DRAFT"
    assert str(t.id) in d1.review_trigger_ids
    assert any(r.startswith("prior_assessment:") for r in d1.evidence_refs)
    db.refresh(a)
    assert a.status == "APPROVED"  # approved record untouched
    assert reg.resolve_current_assessment(system.id, v1.id).assessment.id == a.id
    from rai_gateway.registry.errors import RelationshipError

    with pytest.raises(RelationshipError):
        reg.start_reassessment(v1.id, [uuid.uuid4()], actor="x")


def test_recent_score_coverage_unknown_is_not_zero(stack):
    reg, system, agent, v1, _ = stack
    db = reg._db
    r = recent_version_score(db, ai_system_id=system.id, agent_version_id=v1.id)
    assert r["coverage"] == "UNKNOWN" and r["score"] is None
    _signal(db, system, agent, v1, "LOW")
    r = recent_version_score(db, ai_system_id=system.id, agent_version_id=v1.id)
    assert r["coverage"] == "PARTIAL" and r["score"] == 8


def test_review_bridge_sql_count_and_inline_drain_setting(stack, monkeypatch):
    from rai_gateway.core.config import settings
    from rai_gateway.risk_intelligence.risk_engine import RiskEngine

    reg, system, agent, v1, _ = stack
    db = reg._db

    # Inline drain defaults to False: _drain_review_bridge must leave outbox PENDING.
    monkeypatch.setattr(settings, "risk_review_bridge_inline_drain", False)
    _signal(db, system, agent, v1, "LOW")
    pending_before = (
        db.query(RiskReviewOutbox)
        .filter_by(agent_version_id=v1.id, status="PENDING")
        .count()
    )
    assert pending_before == 1
    RiskEngine(db)._drain_review_bridge()
    assert (
        db.query(RiskReviewOutbox)
        .filter_by(agent_version_id=v1.id, status="PENDING")
        .count()
        == 1
    )

    # Four MEDIUM signals + one LOW signal (total 5 rows, only 4 qualifying):
    # repeat_threshold=5 must NOT trigger yet.
    for _ in range(4):
        _signal(db, system, agent, v1, "MEDIUM")
    bridge = RiskReviewBridge(db)
    bridge.process_pending()
    repeat_triggers = [
        t for t in _open(db, v1.id) if "REPEAT" in (t.dedupe_key or "")
    ]
    assert repeat_triggers == []

    # Fifth qualifying MEDIUM signal crosses repeat_threshold=5 via SQL COUNT(*).
    _signal(db, system, agent, v1, "MEDIUM")
    monkeypatch.setattr(settings, "risk_review_bridge_inline_drain", True)
    RiskEngine(db)._drain_review_bridge()
    repeat_triggers = [
        t for t in _open(db, v1.id) if "REPEAT" in (t.dedupe_key or "")
    ]
    assert len(repeat_triggers) == 1
