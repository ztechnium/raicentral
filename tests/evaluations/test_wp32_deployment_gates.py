"""RAI-WP32: version-bound evidence, comparison, and re-evaluation on material change."""

from __future__ import annotations

import uuid

import pytest

from evaluations.test_wp7_gates_assurance import (
    _approve_system_agent,
    _setup_suites_and_requirements,
)
from rai_gateway.evaluations.comparison import compare_gate_evidence
from rai_gateway.evaluations.domain import EvaluationDimension, GateDecision
from rai_gateway.evaluations.errors import EvaluationConflictError, WaiverDeniedError
from rai_gateway.evaluations.evidence import (
    GATE_EVIDENCE_SCHEMA,
    build_gate_evidence_package,
    extract_run_ids,
)
from rai_gateway.evaluations.gates import evaluate_gate_conditions
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.models.evaluations import AssuranceRecord, EvaluationRun
from rai_gateway.registry.domain import AgentVersionStatus
from rai_gateway.registry.service import RegistryService


def _approved_assessment(registry, system_id, version_id, tier, score):
    a = registry.create_risk_assessment(
        ai_system_id=system_id,
        agent_version_id=version_id,
        assessed_by="tester",
        risk_tier=tier,
        overall_score=score,
        rationale="test rationale",
    )
    registry.transition_risk_assessment(a.id, "SUBMITTED")
    return registry.transition_risk_assessment(a.id, "APPROVED", actor="approver")


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


@pytest.fixture()
def eval_svc(db_session) -> EvaluationService:
    return EvaluationService(db_session)


def _approved_version(registry: RegistryService, stack: dict, *, snapshot: dict):
    version = registry.create_agent_version(
        stack["agent"].id,
        created_by="tester",
        configuration_snapshot=snapshot,
        risk_tier="MEDIUM",
    )
    # Material change may leave version in REASSESSMENT_REQUIRED
    if version.lifecycle_status == AgentVersionStatus.REASSESSMENT_REQUIRED.value:
        registry.transition_agent_version(
            version.id,
            AgentVersionStatus.UNDER_REVIEW.value,
            updated_by="tester",
        )
    elif version.lifecycle_status == AgentVersionStatus.DRAFT.value:
        registry.transition_agent_version(
            version.id,
            AgentVersionStatus.UNDER_REVIEW.value,
            updated_by="tester",
        )
    registry.transition_agent_version(
        version.id, AgentVersionStatus.APPROVED.value, updated_by="tester"
    )
    _approved_assessment(registry, stack["system"].id, version.id, "MEDIUM", 40)
    return version


def test_gate_evaluate_produces_version_bound_evidence(
    db_session, registry, eval_svc, test_organization
):
    stack = _approve_system_agent(registry, uuid.uuid4().hex[:8])
    _setup_suites_and_requirements(
        eval_svc, ai_system_id=stack["system"].id, business_fail=False
    )
    version = _approved_version(
        registry, stack, snapshot={"model": "m1", "prompt": "v1"}
    )
    plan = eval_svc.create_plan(
        agent_version_id=version.id,
        target_environment="PRODUCTION",
        created_by="tester",
    )
    eval_svc.start_runs_for_plan(plan["id"], created_by="tester")
    gate = eval_svc.evaluate_deployment_gate(
        agent_version_id=version.id,
        environment="PRODUCTION",
        evaluated_by="tester",
    )
    assert gate["decision"] in {
        GateDecision.PASS.value,
        GateDecision.PASS_WITH_CONDITIONS.value,
    }
    evidence = gate["version_bound_evidence"]
    assert evidence["schema"] == GATE_EVIDENCE_SCHEMA
    assert evidence["agent_version_id"] == str(version.id)
    assert evidence["config_digest"] == version.configuration_digest
    assert evidence["run_ids"]
    assert evidence["decision"] == gate["decision"]

    fetched = eval_svc.get_gate_evidence(version.id, environment="PRODUCTION")
    assert (
        fetched["version_bound_evidence"]["config_digest"]
        == version.configuration_digest
    )
    assert extract_run_ids(fetched["version_bound_evidence"]) == evidence["run_ids"]


def test_digest_mismatch_blocks_eligibility(
    db_session, registry, eval_svc, test_organization
):
    stack = _approve_system_agent(registry, uuid.uuid4().hex[:8])
    _setup_suites_and_requirements(
        eval_svc, ai_system_id=stack["system"].id, business_fail=False
    )
    version = _approved_version(
        registry, stack, snapshot={"model": "m1", "prompt": "stable"}
    )
    plan = eval_svc.create_plan(
        agent_version_id=version.id,
        target_environment="PRODUCTION",
        created_by="tester",
    )
    eval_svc.start_runs_for_plan(plan["id"], created_by="tester")
    gate = eval_svc.evaluate_deployment_gate(
        agent_version_id=version.id,
        environment="PRODUCTION",
        evaluated_by="tester",
    )
    assert gate["assurance"]["status"] in {"VALID", "CONDITIONAL"}
    assert eval_svc.is_environment_eligible(version.id, "PRODUCTION") is True

    # Simulate digest drift on assurance record (negative)
    row = (
        db_session.query(AssuranceRecord)
        .filter(AssuranceRecord.id == uuid.UUID(gate["assurance"]["id"]))
        .one()
    )
    row.config_digest = "digest-OTHER"
    db_session.commit()
    assert eval_svc.is_environment_eligible(version.id, "PRODUCTION") is False


def test_waiver_non_waivable_denied(db_session, registry, eval_svc, test_organization):
    stack = _approve_system_agent(registry, uuid.uuid4().hex[:8])
    setup = _setup_suites_and_requirements(
        eval_svc, ai_system_id=stack["system"].id, business_fail=True
    )
    version = _approved_version(
        registry, stack, snapshot={"model": "m1", "max_discount_percent": 30}
    )
    plan = eval_svc.create_plan(
        agent_version_id=version.id,
        target_environment="PRODUCTION",
        created_by="tester",
    )
    eval_svc.start_runs_for_plan(plan["id"], created_by="tester")
    gate = eval_svc.evaluate_deployment_gate(
        agent_version_id=version.id,
        environment="PRODUCTION",
        evaluated_by="tester",
    )
    assert gate["decision"] == GateDecision.FAIL.value
    with pytest.raises(WaiverDeniedError):
        eval_svc.request_waiver(
            agent_version_id=version.id,
            justification="please",
            failed_condition={
                "name": "security requirement",
                "type": "EVALUATION_SUITE_SCORE",
                "waivable": False,
                "requirement_id": setup["requirements"]["security"]["id"],
            },
            requester="tester",
        )


def test_compare_detects_suite_and_dimension_regression():
    baseline = build_gate_evidence_package(
        agent_version_id="v1",
        config_digest="d1",
        environment="PRODUCTION",
        decision="PASS",
        runs=[
            {
                "id": "r1",
                "requirement_id": "req-quality",
                "suite_id": "s1",
                "status": "PASSED",
                "score": 1.0,
                "dimension_scores": {
                    "dimensions": [
                        {"dimension": "SECURITY", "score": 1.0},
                        {"dimension": "RESPONSE_QUALITY", "score": 0.95},
                    ]
                },
            }
        ],
    )
    candidate = build_gate_evidence_package(
        agent_version_id="v2",
        config_digest="d2",
        environment="PRODUCTION",
        decision="FAIL",
        runs=[
            {
                "id": "r2",
                "requirement_id": "req-quality",
                "suite_id": "s1",
                "status": "FAILED",
                "score": 0.5,
                "dimension_scores": {
                    "dimensions": [
                        {"dimension": "SECURITY", "score": 0.4},
                        {"dimension": "RESPONSE_QUALITY", "score": 0.95},
                    ]
                },
            }
        ],
    )
    result = compare_gate_evidence(baseline=baseline, candidate=candidate)
    assert result["regression_detected"] is True
    assert result["decision_regression"] is True
    assert result["suite_regressions"]
    assert any(r["dimension"] == "SECURITY" for r in result["dimension_regressions"])


def test_compare_identical_no_regression():
    pkg = build_gate_evidence_package(
        agent_version_id="v1",
        config_digest="d1",
        environment="PRODUCTION",
        decision="PASS",
        runs=[
            {
                "id": "r1",
                "requirement_id": "req-1",
                "score": 0.9,
                "status": "PASSED",
                "dimension_scores": {
                    "dimensions": [{"dimension": "SECURITY", "score": 0.9}]
                },
            }
        ],
    )
    twin = {**pkg, "agent_version_id": "v2", "config_digest": "d2"}
    result = compare_gate_evidence(baseline=pkg, candidate=twin)
    assert result["regression_detected"] is False
    assert result["decision_regression"] is False


def test_compare_versions_service(db_session, registry, eval_svc, test_organization):
    stack = _approve_system_agent(registry, uuid.uuid4().hex[:8])
    _setup_suites_and_requirements(
        eval_svc, ai_system_id=stack["system"].id, business_fail=False
    )
    v1 = _approved_version(registry, stack, snapshot={"model": "m1", "prompt": "a"})
    plan1 = eval_svc.create_plan(
        agent_version_id=v1.id,
        target_environment="PRODUCTION",
        created_by="tester",
    )
    eval_svc.start_runs_for_plan(plan1["id"], created_by="tester")
    g1 = eval_svc.evaluate_deployment_gate(
        agent_version_id=v1.id, environment="PRODUCTION", evaluated_by="tester"
    )
    assert g1["decision"] in {"PASS", "PASS_WITH_CONDITIONS"}

    # Candidate version: material change, evaluate without runs → FAIL (regression)
    v2 = _approved_version(
        registry, stack, snapshot={"model": "m2", "prompt": "b", "max_discount": 30}
    )
    g2 = eval_svc.evaluate_deployment_gate(
        agent_version_id=v2.id, environment="PRODUCTION", evaluated_by="tester"
    )
    assert g2["decision"] == GateDecision.FAIL.value

    comparison = eval_svc.compare_gate_versions(
        candidate_version_id=v2.id,
        baseline_version_id=v1.id,
        environment="PRODUCTION",
    )
    assert comparison["comparison"]["regression_detected"] is True
    assert comparison["comparison"]["decision_regression"] is True

    with pytest.raises(EvaluationConflictError):
        eval_svc.compare_gate_versions(
            candidate_version_id=v1.id,
            baseline_version_id=v1.id,
        )


def test_material_change_reevaluate_pass_and_fail(
    db_session, registry, eval_svc, test_organization
):
    stack = _approve_system_agent(registry, uuid.uuid4().hex[:8])
    _setup_suites_and_requirements(
        eval_svc, ai_system_id=stack["system"].id, business_fail=False
    )
    # First version baseline
    v1 = _approved_version(registry, stack, snapshot={"model": "base", "k": 1})
    plan1 = eval_svc.create_plan(
        agent_version_id=v1.id,
        target_environment="PRODUCTION",
        created_by="tester",
    )
    eval_svc.start_runs_for_plan(plan1["id"], created_by="tester")
    eval_svc.evaluate_deployment_gate(
        agent_version_id=v1.id, environment="PRODUCTION", evaluated_by="tester"
    )

    # Material change → new version in REASSESSMENT_REQUIRED
    v2 = registry.create_agent_version(
        stack["agent"].id,
        created_by="tester",
        configuration_snapshot={"model": "changed", "k": 2},
        risk_tier="MEDIUM",
    )
    db_session.refresh(v2)
    assert v2.material_change_status == "MATERIAL"
    triggers = eval_svc.list_reassessment_triggers(v2.id)
    assert any(t["status"] == "REQUIRED" for t in triggers)

    # Negative: reevaluate without open reassessment on unrelated version
    with pytest.raises(EvaluationConflictError, match="reassessment"):
        eval_svc.reevaluate_after_material_change(
            v1.id,
            evaluated_by="tester",
            require_reassessment=True,
        )

    _approved_assessment(registry, stack["system"].id, v2.id, "MEDIUM", 40)
    # Move to UNDER_REVIEW so plan/runs are allowed operationally
    if v2.lifecycle_status == "REASSESSMENT_REQUIRED":
        registry.transition_agent_version(
            v2.id, AgentVersionStatus.UNDER_REVIEW.value, updated_by="tester"
        )

    plan2 = eval_svc.create_plan(
        agent_version_id=v2.id,
        target_environment="PRODUCTION",
        created_by="tester",
    )
    eval_svc.start_runs_for_plan(plan2["id"], created_by="tester")

    result = eval_svc.reevaluate_after_material_change(
        v2.id,
        evaluated_by="tester",
        environment="PRODUCTION",
    )
    assert result["reassessment_was_required"] is True
    decision = result["gate_evaluation"]["decision"]
    if decision in {GateDecision.PASS.value, GateDecision.PASS_WITH_CONDITIONS.value}:
        assert result["reassessment_completed"] is True
        open_after = [
            t
            for t in result["open_triggers"]
            if t["status"] in {"REQUIRED", "IN_PROGRESS"}
        ]
        assert open_after == []
    else:
        assert result["reassessment_completed"] is False
        assert any(t["status"] == "REQUIRED" for t in result["open_triggers"])


def test_dimension_minimum_score_condition(
    db_session, registry, eval_svc, test_organization
):
    stack = _approve_system_agent(registry, uuid.uuid4().hex[:8])
    suite = eval_svc.create_suite(
        ai_system_id=stack["system"].id,
        suite_key=f"dim-{uuid.uuid4().hex[:6]}",
        name="Dim suite",
        category="SECURITY",
        created_by="tester",
    )
    eval_svc.add_case(
        suite["id"],
        case_key="sec",
        name="Sec",
        input_fixture={"simulate": {"violated": False}},
        expected_behavior={
            "flag": "violated",
            "dimension": EvaluationDimension.SECURITY.value,
        },
        scoring_method="assert_false",
        failure_severity="CRITICAL",
    )
    published = eval_svc.publish_suite(suite["id"])
    version = _approved_version(registry, stack, snapshot={"model": "dim"})
    eval_svc.create_requirement(
        ai_system_id=stack["system"].id,
        name="dim-req",
        category="CUSTOM",
        evaluation_suite_id=published["id"],
        created_by="tester",
        environment_scope="TEST",
        minimum_score=0.5,
        accepted_runner_types=["DETERMINISTIC"],
    )
    plan = eval_svc.create_plan(
        agent_version_id=version.id,
        target_environment="TEST",
        created_by="tester",
    )
    runs = eval_svc.start_runs_for_plan(plan["id"], created_by="tester")
    run = next(r for r in runs if r["suite_id"] == published["id"])
    assert run["status"] == "PASSED"
    orm_run = db_session.query(EvaluationRun).filter_by(id=uuid.UUID(run["id"])).one()

    result = evaluate_gate_conditions(
        db_session,
        ai_system_id=stack["system"].id,
        agent_version_id=version.id,
        environment="PRODUCTION",
        conditions=[
            {
                "type": "DIMENSION_MINIMUM_SCORE",
                "name": "Security dimension",
                "dimension": "SECURITY",
                "minimum_score": 1.0,
                "suite_id": published["id"],
                "waivable": False,
            }
        ],
        requirements=[],
        runs=[orm_run],
        waivers=[],
    )
    assert result.decision == GateDecision.PASS

    fail = evaluate_gate_conditions(
        db_session,
        ai_system_id=stack["system"].id,
        agent_version_id=version.id,
        environment="PRODUCTION",
        conditions=[
            {
                "type": "DIMENSION_MINIMUM_SCORE",
                "name": "Security dimension",
                "dimension": "SECURITY",
                "minimum_score": 1.01,
                "suite_id": published["id"],
                "waivable": False,
            }
        ],
        requirements=[],
        runs=[orm_run],
        waivers=[],
    )
    assert fail.decision == GateDecision.FAIL
