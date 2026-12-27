"""TEST-26: failure injection for the closed-loop governance path.

Runtime errors, stale revisions/fingerprints, interrupted jobs and concurrent
changes must fail *safe* (deny, never fail open) and recover without losing a
review event or leaving a half-written trigger.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from rai_gateway.evaluations import readiness as readiness_mod
from rai_gateway.evaluations.readiness import (
    ReadinessMode,
    effective_policy,
    set_policy,
)
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.models.evaluations import ReadinessPolicy, ReassessmentTrigger
from rai_gateway.models.risk_intelligence import RiskReviewOutbox, RiskSignal
from rai_gateway.registry.assessment import AssessmentValidity
from rai_gateway.registry.eligibility import EligibilityService
from rai_gateway.registry.errors import InvalidTransitionError
from rai_gateway.registry.service import RegistryService
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
from rai_gateway.risk_intelligence.review_bridge import (
    ReviewRules,
    RiskReviewBridge,
)
from rai_gateway.risk_intelligence.risk_engine import RiskEngine
from rai_gateway.risk_intelligence.risk_state import RiskStateService
from rai_gateway.workers.runtime_events import process_risk_review_outbox


@pytest.fixture()
def stack(db_session, test_organization):
    reg = RegistryService(db_session)
    k = uuid.uuid4().hex[:8]
    system = reg.create_ai_system(system_key=f"fi-{k}", name="FI", created_by="t")
    agent = reg.create_agent(system.id, agent_key=f"fa-{k}", name="A", created_by="t")
    version = reg.create_agent_version(agent.id, created_by="t", risk_tier="MEDIUM")
    return reg, system, agent, version


def _approve(reg, system, version, score=20, tier="LOW"):
    a = reg.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=version.id,
        assessed_by="x",
        risk_tier=tier,
        overall_score=score,
        rationale="synthetic",
    )
    reg.transition_risk_assessment(a.id, "SUBMITTED")
    return reg.transition_risk_assessment(
        a.id, "APPROVED", actor="approver", reason="ok"
    )


def _signal(db, system, agent, version, severity="CRITICAL"):
    s = RiskIntelligenceRepository(db).create_signal(
        ai_system_id=system.id,
        agent_id=agent.id,
        agent_version_id=version.id,
        signal_type="UNSAFE_TOOL_INTENT",
        source_type="RAI_AUTHORITATIVE",
        confidence=1.0,
        severity=severity,
        occurred_at=datetime.now(timezone.utc),
    )
    RiskStateService(db).apply_signal(s)
    return s


def _open(db, version_id):
    return (
        db.query(ReassessmentTrigger)
        .filter(
            ReassessmentTrigger.agent_version_id == version_id,
            ReassessmentTrigger.status.in_(["REQUIRED", "IN_PROGRESS"]),
        )
        .all()
    )


def _boom(*_a, **_k):
    raise RuntimeError("injected failure")


# ---- evaluator / eligibility errors fail closed ------------------------------
def test_evaluator_exception_denies_never_allows(stack, monkeypatch):
    reg, system, agent, version = stack
    db = reg._db
    ev = EvaluationService(db)
    assert ev.is_environment_eligible(version.id, "PRODUCTION") in (True, False)
    monkeypatch.setattr(EvaluationService, "evaluate_readiness", _boom)
    assert ev.is_environment_eligible(version.id, "PRODUCTION") is False
    ok, reason = EligibilityService(db)._check_assurance(
        version.id, environment="PRODUCTION"
    )
    assert ok is False and "failed closed" in reason


def test_policy_lookup_failure_denies(stack, monkeypatch):
    reg, system, agent, version = stack
    ev = EvaluationService(reg._db)
    monkeypatch.setattr(readiness_mod, "effective_policy", _boom)
    assert ev.is_environment_eligible(version.id, "PRODUCTION") is False


def test_unknown_version_is_blocking_not_eligible(stack):
    ev = EvaluationService(stack[0]._db)
    res = ev.evaluate_readiness(uuid.uuid4(), "PRODUCTION")
    assert (
        res.eligible is False
        and res.blocking_failures[0].reason_code == "VERSION_NOT_FOUND"
    )


# ---- stale revision / fingerprint -------------------------------------------
def test_stale_expected_revision_is_rejected_and_changes_nothing(stack):
    reg, system, agent, version = stack
    a = reg.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=version.id,
        assessed_by="x",
        risk_tier="LOW",
        overall_score=10,
        rationale="r",
    )
    with pytest.raises(InvalidTransitionError):
        reg.transition_risk_assessment(
            a.id, "SUBMITTED", expected_revision=a.assessment_version + 7
        )
    reg._db.refresh(a)
    assert a.status == "DRAFT"


def test_superseded_assessment_cannot_be_reapproved(stack):
    reg, system, agent, version = stack
    first = _approve(reg, system, version, 10)
    second = _approve(reg, system, version, 30, "MEDIUM")
    reg._db.refresh(first)
    assert first.status == "SUPERSEDED" and second.status == "APPROVED"
    with pytest.raises(InvalidTransitionError):
        reg.transition_risk_assessment(first.id, "APPROVED", actor="approver")
    cur = reg.resolve_current_assessment(system.id, version.id)
    assert cur.assessment.id == second.id


def test_stale_fingerprint_makes_assessment_stale_and_strict_denies(stack):
    reg, system, agent, version = stack
    db = reg._db
    version.governance_fingerprint = "gov-fp-v1:at-approval"
    db.commit()
    a = _approve(reg, system, version)
    assert a.configuration_fingerprint == "gov-fp-v1:at-approval"
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="strict",
        actor="admin",
    )
    ev = EvaluationService(db)
    fp = "gov-fp-v1:at-approval"
    assert (
        reg.resolve_current_assessment(
            system.id, version.id, current_fingerprint=fp
        ).validity
        == AssessmentValidity.CURRENT
    )
    # the version's governed configuration moves on after approval
    version.governance_fingerprint = "gov-fp-v1:changed-after-approval"
    db.commit()
    cur = reg.resolve_current_assessment(
        system.id, version.id, current_fingerprint=version.governance_fingerprint
    )
    assert cur.assessment is None and cur.validity == AssessmentValidity.STALE
    res = ev.evaluate_readiness(version.id, "PRODUCTION", include_lifecycle=False)
    assert res.eligible is False
    db.refresh(a)
    assert a.status == "APPROVED"  # evidence is never rewritten, only judged stale


def test_policy_change_applies_immediately_without_stale_cache(stack):
    reg, system, agent, version = stack
    db = reg._db
    ev = EvaluationService(db)
    assert (
        effective_policy(db, system.id, "PRODUCTION")[0] == ReadinessMode.COMPATIBILITY
    )
    before = ev.evaluate_readiness(version.id, "PRODUCTION", include_lifecycle=False)
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="tighten",
        actor="admin",
    )
    after = ev.evaluate_readiness(version.id, "PRODUCTION", include_lifecycle=False)
    assert after.mode == ReadinessMode.STRICT and after.policy_revision == 1
    assert after.eligible is False  # no approved assessment under strict
    assert before.policy_revision == 0


# ---- concurrency --------------------------------------------------------------
def _sessions(db_engine, n):
    maker = sessionmaker(bind=db_engine["engine"], autocommit=False, autoflush=False)
    return [maker() for _ in range(n)]


def _run_threads(fns):
    errors: list[BaseException] = []
    barrier = threading.Barrier(len(fns))

    def wrap(fn):
        def run():
            try:
                barrier.wait(timeout=10)
                fn()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        return run

    ts = [threading.Thread(target=wrap(f)) for f in fns]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=60)
    return errors


def test_concurrent_policy_changes_never_duplicate_a_revision(stack, db_engine):
    reg, system, *_ = stack
    sessions = _sessions(db_engine, 6)
    modes = ["STRICT", "COMPATIBILITY"] * 3
    fns = [
        (
            lambda s=s, m=m, i=i: set_policy(
                s,
                ai_system_id=system.id,
                environment="PRODUCTION",
                mode=m,
                reason=f"change {i}",
                actor=f"admin-{i}",
            )
        )
        for i, (s, m) in enumerate(zip(sessions, modes))
    ]
    errors = _run_threads(fns)
    for s in sessions:
        s.close()
    assert errors == []
    with db_engine["engine"].connect() as c:
        revs = [
            r[0]
            for r in c.execute(
                text(
                    "SELECT revision FROM readiness_policies WHERE ai_system_id = CAST(:s AS uuid) ORDER BY revision"
                ),
                {"s": str(system.id)},
            )
        ]
    assert revs == list(range(1, 7))  # every change recorded once, no ties
    reg._db.expire_all()
    mode, rev = effective_policy(reg._db, system.id, "PRODUCTION")
    top = (
        reg._db.query(ReadinessPolicy)
        .filter_by(ai_system_id=system.id, revision=rev)
        .one()
    )
    assert mode.value == top.mode  # effective mode is exactly the highest revision


def test_concurrent_approvals_leave_exactly_one_approved(stack, db_engine):
    reg, system, agent, version = stack
    drafts = []
    for score in (10, 30):
        a = reg.create_risk_assessment(
            ai_system_id=system.id,
            agent_version_id=version.id,
            assessed_by="x",
            risk_tier="LOW",
            overall_score=score,
            rationale="r",
        )
        reg.transition_risk_assessment(a.id, "SUBMITTED")
        drafts.append(a.id)
    sessions = _sessions(db_engine, 2)
    fns = [
        (
            lambda s=s, d=d: RegistryService(s).transition_risk_assessment(
                d, "APPROVED", actor="approver", reason="race"
            )
        )
        for s, d in zip(sessions, drafts)
    ]
    errors = _run_threads(fns)
    for s in sessions:
        s.close()
    # either serialized (second supersedes first) or one loser is refused - never two APPROVED
    assert all(isinstance(e, Exception) for e in errors)
    with db_engine["engine"].connect() as c:
        rows = c.execute(
            text(
                "SELECT status FROM risk_assessments WHERE agent_version_id = CAST(:v AS uuid)"
            ),
            {"v": str(version.id)},
        ).fetchall()
    statuses = sorted(r[0] for r in rows)
    assert statuses.count("APPROVED") == 1
    assert len(rows) == 2


def test_concurrent_identical_events_open_one_trigger(stack, db_engine):
    reg, system, agent, version = stack
    _signal(reg._db, system, agent, version)
    reg._db.commit()
    sessions = _sessions(db_engine, 4)
    fns = [
        (lambda x=x: (RiskReviewBridge(x).process_pending(), x.commit()))
        for x in sessions
    ]
    errors = _run_threads(fns)
    for x in sessions:
        x.close()
    assert errors == [] or all(isinstance(e, Exception) for e in errors)
    reg._db.expire_all()
    assert len(_open(reg._db, version.id)) == 1


# ---- interrupted jobs / lost events ------------------------------------------
def test_crash_after_partial_work_rolls_back_and_retry_is_exact(stack, monkeypatch):
    reg, system, agent, version = stack
    db = reg._db
    _signal(db, system, agent, version)
    bridge = RiskReviewBridge(db)
    real = bridge._on_signal

    def crash_after_work(row):
        real(row)  # trigger inserted ...
        raise RuntimeError("worker killed mid-event")  # ... then the job dies

    monkeypatch.setattr(bridge, "_on_signal", crash_after_work)
    assert bridge.process_pending()["failed"] >= 1
    assert _open(db, version.id) == []  # half-written trigger rolled back
    row = (
        db.query(RiskReviewOutbox)
        .filter(RiskReviewOutbox.agent_version_id == version.id)
        .one()
    )
    assert row.status == "PENDING" and row.attempts == 1 and "killed" in row.last_error

    monkeypatch.undo()
    stats = RiskReviewBridge(db).process_pending()
    assert stats["processed"] >= 1
    assert len(_open(db, version.id)) == 1
    db.refresh(row)
    assert row.status == "DONE" and row.last_error is None
    RiskReviewBridge(db).process_pending()  # replay is a no-op
    assert len(_open(db, version.id)) == 1


def test_poison_event_does_not_block_others_and_is_never_dropped(stack, monkeypatch):
    reg, system, agent, version = stack
    db = reg._db
    k = uuid.uuid4().hex[:6]
    system2 = reg.create_ai_system(system_key=f"fi2-{k}", name="FI2", created_by="t")
    agent2 = reg.create_agent(
        system2.id, agent_key=f"fa2-{k}", name="A", created_by="t"
    )
    v2 = reg.create_agent_version(agent2.id, created_by="t", risk_tier="MEDIUM")
    bad = _signal(db, system, agent, version)
    _signal(db, system2, agent2, v2)
    bridge = (
        RiskReviewBridge(db, rules=ReviewRules(max_attempts=2))
        if "rules" in RiskReviewBridge.__init__.__code__.co_varnames
        else RiskReviewBridge(db)
    )
    real = bridge._on_signal

    def selective(row):
        if row.source_id == bad.id:
            raise RuntimeError("poison")
        return real(row)

    monkeypatch.setattr(bridge, "_on_signal", selective)
    for _ in range(6):
        stats = bridge.process_pending()
    assert len(_open(db, v2.id)) == 1  # healthy event never starved
    assert _open(db, version.id) == []
    poison = db.query(RiskReviewOutbox).filter_by(source_id=bad.id).one()
    assert poison.status == "PENDING" and poison.attempts >= 1  # retained, not dropped
    if bridge._rules.max_attempts <= poison.attempts:
        assert stats["stalled"] >= 1  # visible to operators

    # operator fix + replay recovers it
    monkeypatch.undo()
    poison.attempts = 0
    db.flush()
    RiskReviewBridge(db).process_pending()
    assert len(_open(db, version.id)) == 1


def test_enqueue_is_atomic_with_the_signal_write(stack, monkeypatch, db_engine):
    reg, system, agent, version = stack
    db = reg._db
    import rai_gateway.risk_intelligence.review_bridge as rb

    monkeypatch.setattr(rb, "enqueue", _boom)
    marker = f"atomic-{uuid.uuid4().hex[:6]}"
    with pytest.raises(RuntimeError):
        RiskIntelligenceRepository(db).create_signal(
            ai_system_id=system.id,
            agent_id=agent.id,
            agent_version_id=version.id,
            signal_type=marker,
            source_type="RAI_AUTHORITATIVE",
            confidence=1.0,
            severity="HIGH",
            occurred_at=datetime.now(timezone.utc),
        )
    db.rollback()
    assert db.query(RiskSignal).filter(RiskSignal.signal_type == marker).count() == 0


def test_inline_drain_failure_never_breaks_enforcement_and_worker_recovers(
    stack, monkeypatch
):
    reg, system, agent, version = stack
    db = reg._db
    _signal(db, system, agent, version)
    engine = RiskEngine(db)
    monkeypatch.setattr(RiskReviewBridge, "process_pending", _boom)
    engine._drain_review_bridge()  # swallowed: the request path is unaffected
    monkeypatch.undo()
    pending = (
        db.query(RiskReviewOutbox)
        .filter(
            RiskReviewOutbox.agent_version_id == version.id,
            RiskReviewOutbox.status == "PENDING",
        )
        .count()
    )
    assert (
        pending == 1 and _open(db, version.id) == []
    )  # event retained, nothing opened yet
    assert process_risk_review_outbox(db) >= 1  # reconciler worker picks it up
    assert len(_open(db, version.id)) == 1


def test_risk_never_overrides_an_authority_denial(stack):
    """A low observed score / approved LOW assessment cannot make a denied version eligible."""
    reg, system, agent, version = stack
    db = reg._db
    _approve(reg, system, version, 5, "LOW")
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="strict",
        actor="admin",
    )
    _signal(db, system, agent, version, "CRITICAL")
    RiskReviewBridge(db).process_pending()
    ev = EvaluationService(db)
    # approved assessment is untouched, yet the version is not eligible (no evidence/gate)
    res = ev.evaluate_readiness(version.id, "PRODUCTION", include_lifecycle=False)
    assert res.eligible is False
    assert (
        reg.resolve_current_assessment(system.id, version.id).validity
        == AssessmentValidity.CURRENT
    )
