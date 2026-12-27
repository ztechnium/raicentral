"""WP3: canonical readiness evaluator, strict/compat policy, gate binding."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.evaluations.readiness import (
    ReadinessMode,
    effective_policy,
    set_policy,
)
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.registry.eligibility import EligibilityService
from rai_gateway.registry.service import RegistryService


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


@pytest.fixture()
def eval_svc(db_session) -> EvaluationService:
    return EvaluationService(db_session)


@pytest.fixture()
def stack(registry, test_organization):
    system = registry.create_ai_system(
        system_key=f"rd-{uuid.uuid4().hex[:8]}", name="S", created_by="t"
    )
    registry.transition_ai_system(system.id, "UNDER_REVIEW", updated_by="t")
    registry.transition_ai_system(system.id, "APPROVED", updated_by="t")
    agent = registry.create_agent(
        system.id, agent_key=f"a-{uuid.uuid4().hex[:6]}", name="A", created_by="t"
    )
    registry.transition_agent(agent.id, "UNDER_REVIEW", updated_by="t")
    registry.transition_agent(agent.id, "APPROVED", updated_by="t")
    version = registry.create_agent_version(
        agent.id, created_by="t", risk_tier="MEDIUM"
    )
    for st in ("UNDER_REVIEW", "APPROVED"):
        registry.transition_agent_version(version.id, st, updated_by="t")
    return system, agent, version


def _approve_assessment(registry, system, version):
    a = registry.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=version.id,
        assessed_by="assessor",
        risk_tier="MEDIUM",
        overall_score=40,
        rationale="ok",
    )
    registry.transition_risk_assessment(a.id, "SUBMITTED")
    return registry.transition_risk_assessment(a.id, "APPROVED", actor="approver")


def _codes(result):
    return {c.code: c for c in result.checks}


def test_default_is_compatibility_and_legacy_gap_is_not_verified(stack, eval_svc):
    system, _, version = stack
    assert effective_policy(eval_svc._db, system.id, "PRODUCTION") == (
        ReadinessMode.COMPATIBILITY,
        0,
    )
    r = eval_svc.evaluate_readiness(version.id, "PRODUCTION")
    c = _codes(r)
    # legacy: eligible, but visibly NOT verified (never a plain PASS / VALID)
    assert r.eligible is True
    assert (
        c["REQUIREMENTS"].status.value == "NOT_EVIDENCED"
        and not c["REQUIREMENTS"].blocking
    )
    assert c["ASSESSMENT"].status.value == "NOT_EVIDENCED"
    assert r.assurance_status == "NOT_CONFIGURED"
    reason = EligibilityService(eval_svc._db).evaluate(
        system_id=system.id, agent_id=version.agent_id, version_id=version.id
    )
    assert reason.eligible and any("NOT_CONFIGURED" in n for n in reason.notes)


def test_strict_denies_missing_assessment_and_requirements(stack, eval_svc, registry):
    system, _, version = stack
    set_policy(
        eval_svc._db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="pilot",
        actor="gov",
    )
    r = eval_svc.evaluate_readiness(version.id, "PRODUCTION")
    assert (
        r.eligible is False
        and r.mode is ReadinessMode.STRICT
        and r.policy_revision == 1
    )
    assert {"ASSESSMENT", "REQUIREMENTS", "GATE"} <= {
        c.code for c in r.blocking_failures
    }
    # approving the assessment alone is not enough: requirements/gate still missing
    _approve_assessment(registry, system, version)
    r2 = eval_svc.evaluate_readiness(version.id, "PRODUCTION")
    assert r2.eligible is False
    assert "ASSESSMENT" not in {c.code for c in r2.blocking_failures}
    # runtime eligibility path agrees with the canonical evaluator
    res = EligibilityService(eval_svc._db).evaluate(
        system_id=system.id, agent_id=version.agent_id, version_id=version.id
    )
    assert res.eligible is False and "readiness failed" in res.reason


def test_draft_assessment_is_ineligible_in_strict(stack, eval_svc, registry):
    system, _, version = stack
    set_policy(
        eval_svc._db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="pilot",
        actor="gov",
    )
    registry.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=version.id,
        assessed_by="a",
        risk_tier="MEDIUM",
        overall_score=40,
        rationale="draft",
    )
    c = _codes(eval_svc.evaluate_readiness(version.id, "PRODUCTION"))
    assert c["ASSESSMENT"].status.value == "FAIL" and c["ASSESSMENT"].blocking


def test_badge_never_contradicts_blocking_failure(stack, eval_svc):
    system, _, version = stack
    set_policy(
        eval_svc._db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="pilot",
        actor="gov",
    )
    dto = eval_svc.deployment_readiness(version.id)
    assert dto["eligible"] is False and dto["blocking_failures"]
    assert all(f["status"] in ("FAIL", "NOT_EVIDENCED") for f in dto["open_failures"])
    assert dto["mode"] == "STRICT" and dto["policy_revision"] == 1
    assert dto["assurance_status"] in {"MISSING", "NOT_CONFIGURED"}


def test_policy_is_append_only_per_environment(stack, eval_svc):
    system, _, _ = stack
    db = eval_svc._db
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="on",
        actor="g",
    )
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="COMPATIBILITY",
        reason="rollback",
        actor="g",
    )
    assert effective_policy(db, system.id, "PRODUCTION") == (
        ReadinessMode.COMPATIBILITY,
        2,
    )
    assert effective_policy(db, system.id, "STAGING") == (
        ReadinessMode.COMPATIBILITY,
        0,
    )
    with pytest.raises(ValueError):
        set_policy(
            db,
            ai_system_id=system.id,
            environment="PRODUCTION",
            mode="STRICT",
            reason=" ",
            actor="g",
        )
    with pytest.raises(ValueError):
        set_policy(
            db,
            ai_system_id=system.id,
            environment="PRODUCTION",
            mode="OFF",
            reason="x",
            actor="g",
        )


def _finding(db, system, agent, version, severity):
    from rai_gateway.models.risk_intelligence import RuntimeRiskFinding

    f = RuntimeRiskFinding(
        ai_system_id=system.id,
        agent_id=agent.id,
        agent_version_id=version.id,
        finding_type="UNSAFE_TOOL_INTENT",
        severity=severity,
        title="t",
        status="OPEN",
    )
    db.add(f)
    db.commit()
    return f


def test_critical_finding_blocks_strict_only_and_noncritical_never(stack, eval_svc):
    system, agent, version = stack
    db = eval_svc._db
    _finding(db, system, agent, version, "CRITICAL")
    legacy = eval_svc.evaluate_readiness(version.id, "PRODUCTION")
    assert legacy.eligible is True  # compatibility: existing behaviour preserved
    f = _codes(legacy)["FINDINGS"]
    assert f.status.value == "FAIL" and not f.blocking  # shown, not hidden
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="pilot",
        actor="g",
    )
    strict = eval_svc.evaluate_readiness(version.id, "PRODUCTION")
    assert "FINDINGS" in {c.code for c in strict.blocking_failures}


def test_noncritical_finding_does_not_deny_in_strict(stack, eval_svc):
    system, agent, version = stack
    db = eval_svc._db
    _finding(db, system, agent, version, "MEDIUM")
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="pilot",
        actor="g",
    )
    r = eval_svc.evaluate_readiness(version.id, "PRODUCTION")
    f = _codes(r)["FINDINGS"]
    assert f.reason_code == "NON_BLOCKING_FINDING_OPEN" and not f.blocking


def test_assurance_bound_to_other_assessment_is_denied(stack, eval_svc, registry):
    from rai_gateway.models.evaluations import AssuranceRecord

    system, _, version = stack
    db = eval_svc._db
    _approve_assessment(registry, system, version)
    db.add(
        AssuranceRecord(
            ai_system_id=system.id,
            agent_version_id=version.id,
            environment="PRODUCTION",
            status="VALID",
            assessment_id=uuid.uuid4(),
            decision_package={"x": 1},
            governance_fingerprint=version.governance_fingerprint,
            created_by="t",
        )
    )
    db.commit()
    r = eval_svc.evaluate_readiness(version.id, "PRODUCTION")
    gate = _codes(r)["GATE"]
    assert gate.status.value == "FAIL" and gate.reason_code == "ASSESSMENT_CHANGED"
    assert len(gate.evidence_refs) == 1  # the offending assurance record


def test_strict_reassessment_requires_fresh_approved_assessment(
    stack, eval_svc, registry
):
    from rai_gateway.models.evaluations import ReassessmentTrigger

    system, _, version = stack
    db = eval_svc._db
    set_policy(
        db,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="pilot",
        actor="g",
    )
    trig = ReassessmentTrigger(
        ai_system_id=system.id,
        agent_version_id=version.id,
        trigger_type="MANUAL",
        status="REQUIRED",
        reason="r",
    )
    db.add(trig)
    db.commit()
    assert eval_svc._reassessment_evidence_satisfied(version.id, "PRODUCTION") is False
    _approve_assessment(registry, system, version)  # approved after the trigger
    assert eval_svc._reassessment_evidence_satisfied(version.id, "PRODUCTION") is True
