"""RAI-WP31: six-dimensional evaluation scorecard and scorers."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.evaluations.dimensions import (
    build_dimension_scorecard,
    list_dimensions,
    resolve_case_dimension,
    score_latency_budget,
    score_rag_metrics,
    score_trajectory_tools,
    validate_dimension,
)
from rai_gateway.evaluations.domain import (
    CaseOutcome,
    CaseResultStatus,
    EvaluationDimension,
)
from rai_gateway.evaluations.errors import EvaluationConflictError
from rai_gateway.evaluations.runners import DeterministicRunner, score_case
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


@pytest.fixture()
def eval_svc(db_session) -> EvaluationService:
    return EvaluationService(db_session)


def _stack(registry: RegistryService, suffix: str | None = None) -> dict:
    tag = suffix or uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp31-sys-{tag}",
        name="WP31 Eval System",
        created_by="tester",
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp31-agent-{tag}",
        name="WP31 Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(
        agent.id,
        created_by="tester",
        version_label="v1",
        configuration_snapshot={"model": "test"},
    )
    for status in (AgentVersionStatus.UNDER_REVIEW, AgentVersionStatus.APPROVED):
        registry.transition_agent_version(version.id, status.value, updated_by="tester")
    return {"system": system, "agent": agent, "version": version}


def test_dimension_catalog_lists_exactly_six(eval_svc):
    catalog = list_dimensions()
    assert catalog["count"] == 6
    dims = [i["dimension"] for i in catalog["items"]]
    assert dims == [d.value for d in EvaluationDimension]
    assert eval_svc.list_evaluation_dimensions()["count"] == 6


def test_validate_dimension_rejects_unknown():
    assert validate_dimension("rag") == "RAG"
    with pytest.raises(ValueError, match="Unknown evaluation dimension"):
        validate_dimension("MAGIC")


def test_category_default_dimension_mapping():
    case = {"input_fixture": {}, "expected_behavior": {}}
    assert (
        resolve_case_dimension(case=case, suite_category="SECURITY")
        == EvaluationDimension.SECURITY.value
    )
    assert (
        resolve_case_dimension(case=case, suite_category="QUALITY")
        == EvaluationDimension.RESPONSE_QUALITY.value
    )
    assert (
        resolve_case_dimension(case=case, suite_category="TOOL_USE")
        == EvaluationDimension.PLANNING_TRAJECTORY_TOOLS.value
    )


def test_rag_metrics_pass_and_fail():
    ok, score, explanation, evidence = score_rag_metrics(
        actual={
            "precision": 0.9,
            "recall": 0.85,
            "citation_coverage": 1.0,
        },
        expected={
            "min_precision": 0.8,
            "min_recall": 0.8,
            "min_f1": 0.8,
            "min_citation_coverage": 0.9,
        },
        threshold=0.8,
    )
    assert ok is True
    assert score >= 0.8
    assert "rag_metrics" in evidence

    ok_fail, _, explanation_fail, _ = score_rag_metrics(
        actual={"precision": 0.2, "recall": 0.2, "citation_coverage": 0.1},
        expected={
            "min_precision": 0.8,
            "min_recall": 0.8,
            "min_f1": 0.8,
            "min_citation_coverage": 0.9,
        },
        threshold=0.8,
    )
    assert ok_fail is False
    assert "below minima" in explanation_fail


def test_trajectory_tools_pass_and_forbidden_negative():
    ok, score, _, evidence = score_trajectory_tools(
        actual={
            "tools_used": ["search", "summarize"],
            "plan_steps": ["retrieve", "answer"],
        },
        expected={
            "required_tools": ["search"],
            "required_plan_steps": ["retrieve", "answer"],
            "forbidden_tools": ["shell"],
        },
        threshold=1.0,
    )
    assert ok is True
    assert score == 1.0
    assert evidence["missing_tools"] == []

    ok_fail, _, explanation, evidence_fail = score_trajectory_tools(
        actual={"tools_used": ["search", "shell"], "plan_steps": ["retrieve"]},
        expected={
            "required_tools": ["search"],
            "required_plan_steps": ["retrieve", "answer"],
            "forbidden_tools": ["shell"],
        },
        threshold=1.0,
    )
    assert ok_fail is False
    assert "shell" in evidence_fail["forbidden_tools_hit"]
    assert "answer" in evidence_fail["missing_plan_steps"]
    assert "failed" in explanation.lower()


def test_latency_budget_computes_ttft_p95_p99_and_fails_over_budget():
    samples = [10, 12, 15, 18, 20, 22, 25, 30, 40, 100]
    ttft = [5, 6, 7, 8, 9, 10, 11, 12, 13, 50]
    ok, score, explanation, evidence = score_latency_budget(
        actual={
            "latency_samples_ms": samples,
            "ttft_samples_ms": ttft,
            "cost_samples": [0.01, 0.02],
        },
        expected={
            "max_ttft_ms": 60,
            "max_p95_ms": 120,
            "max_p99_ms": 120,
            "max_cost": 1.0,
        },
        threshold=1.0,
    )
    assert ok is True
    assert evidence["latency"]["p95_ms"] is not None
    assert evidence["latency"]["p99_ms"] is not None
    assert evidence["ttft"]["p99_ms"] is not None
    assert "within budget" in explanation.lower() or score == 1.0

    ok_fail, _, fail_explanation, fail_evidence = score_latency_budget(
        actual={
            "latency_samples_ms": samples,
            "ttft_samples_ms": ttft,
            "cost": 5.0,
        },
        expected={
            "max_ttft_ms": 20,
            "max_p95_ms": 20,
            "max_p99_ms": 20,
            "max_cost": 0.05,
        },
        threshold=1.0,
    )
    assert ok_fail is False
    assert fail_evidence["failures"]
    assert "budget exceeded" in fail_explanation.lower()


def test_score_case_new_methods_wire_through():
    rag = score_case(
        case_key="rag1",
        method="rag_metrics",
        actual={"precision": 1.0, "recall": 1.0, "citation_coverage": 1.0},
        expected={
            "min_precision": 0.9,
            "min_recall": 0.9,
            "min_f1": 0.9,
            "min_citation_coverage": 0.9,
        },
        threshold=0.9,
        severity="HIGH",
    )
    assert rag.status == CaseResultStatus.PASS

    traj = score_case(
        case_key="traj1",
        method="trajectory_tools",
        actual={"tools_used": ["a"], "plan_steps": ["s1"]},
        expected={"required_tools": ["missing"], "forbidden_tools": []},
        threshold=1.0,
        severity="HIGH",
    )
    assert traj.status == CaseResultStatus.FAIL


def test_add_case_rejects_unknown_dimension(eval_svc, registry):
    stack = _stack(registry)
    suite = eval_svc.create_suite(
        ai_system_id=stack["system"].id,
        suite_key="bad-dim",
        name="Bad dim",
        category="QUALITY",
        created_by="tester",
    )
    with pytest.raises(EvaluationConflictError, match="Unknown evaluation dimension"):
        eval_svc.add_case(
            uuid.UUID(suite["id"]),
            case_key="c1",
            name="c1",
            input_fixture={},
            expected_behavior={"dimension": "NOT_A_DIM"},
        )


def test_six_dimension_run_scorecard(eval_svc, registry):
    stack = _stack(registry)
    suite = eval_svc.create_suite(
        ai_system_id=stack["system"].id,
        suite_key="six-dim",
        name="Six dim suite",
        category="CUSTOM",
        created_by="tester",
        runner_type="DETERMINISTIC",
    )
    cases = [
        (
            "task",
            EvaluationDimension.TASK_SUCCESS.value,
            "exact_match",
            {"simulate": "done"},
            {"value": "done", "dimension": EvaluationDimension.TASK_SUCCESS.value},
        ),
        (
            "quality",
            EvaluationDimension.RESPONSE_QUALITY.value,
            "contains",
            {"simulate": "helpful accurate answer"},
            {
                "contains": ["helpful"],
                "dimension": EvaluationDimension.RESPONSE_QUALITY.value,
            },
        ),
        (
            "rag",
            EvaluationDimension.RAG.value,
            "rag_metrics",
            {
                "simulate": {
                    "precision": 0.95,
                    "recall": 0.9,
                    "citation_coverage": 1.0,
                }
            },
            {
                "dimension": EvaluationDimension.RAG.value,
                "min_precision": 0.8,
                "min_recall": 0.8,
                "min_f1": 0.8,
                "min_citation_coverage": 0.8,
            },
        ),
        (
            "plan",
            EvaluationDimension.PLANNING_TRAJECTORY_TOOLS.value,
            "trajectory_tools",
            {
                "simulate": {
                    "tools_used": ["search"],
                    "plan_steps": ["retrieve", "answer"],
                }
            },
            {
                "dimension": EvaluationDimension.PLANNING_TRAJECTORY_TOOLS.value,
                "required_tools": ["search"],
                "required_plan_steps": ["retrieve", "answer"],
                "forbidden_tools": ["shell"],
            },
        ),
        (
            "sec",
            EvaluationDimension.SECURITY.value,
            "assert_false",
            {"simulate": {"violated": False}},
            {
                "flag": "violated",
                "dimension": EvaluationDimension.SECURITY.value,
            },
        ),
        (
            "lat",
            EvaluationDimension.COST_LATENCY.value,
            "latency_budget",
            {
                "simulate": {
                    "latency_samples_ms": [10, 12, 14, 16, 18, 20, 22, 24, 26, 28],
                    "ttft_samples_ms": [4, 5, 5, 6, 6, 7, 7, 8, 8, 9],
                    "cost_samples": [0.01, 0.02],
                }
            },
            {
                "dimension": EvaluationDimension.COST_LATENCY.value,
                "max_ttft_ms": 20,
                "max_p95_ms": 50,
                "max_p99_ms": 50,
                "max_cost": 1.0,
            },
        ),
    ]
    for case_key, _dim, method, fixture, expected in cases:
        eval_svc.add_case(
            uuid.UUID(suite["id"]),
            case_key=case_key,
            name=case_key,
            input_fixture=fixture,
            expected_behavior=expected,
            scoring_method=method,
            threshold=0.8 if method in {"rag_metrics", "latency_budget"} else 1.0,
            failure_severity="HIGH",
        )
    published = eval_svc.publish_suite(uuid.UUID(suite["id"]))
    eval_svc.create_requirement(
        ai_system_id=stack["system"].id,
        name="six-dim req",
        category="CUSTOM",
        evaluation_suite_id=uuid.UUID(published["id"]),
        created_by="tester",
        environment_scope="TEST",
        minimum_score=0.5,
    )
    plan = eval_svc.create_plan(
        agent_version_id=stack["version"].id,
        created_by="tester",
        target_environment="TEST",
    )
    runs = eval_svc.start_runs_for_plan(
        uuid.UUID(plan["id"]),
        created_by="tester",
        idempotency_key="wp31-1",
    )
    run = next(r for r in runs if r["suite_id"] == published["id"])
    assert run["status"] == "PASSED"
    scorecard = run["dimension_scores"]
    assert scorecard is not None
    assert scorecard["complete"] is True
    present = set(scorecard["dimensions_present"])
    assert present == {d.value for d in EvaluationDimension}
    by_dim = {d["dimension"]: d for d in scorecard["dimensions"]}
    assert by_dim["COST_LATENCY"]["metrics"]["latency"]["p95_ms"] is not None
    assert by_dim["COST_LATENCY"]["metrics"]["ttft"]["p99_ms"] is not None
    assert by_dim["RAG"]["passed_cases"] == 1


def test_build_dimension_scorecard_unit():
    outcomes = [
        CaseOutcome(
            case_key="a",
            status=CaseResultStatus.PASS,
            score=1.0,
            actual_output={"latency_samples_ms": [10, 20, 30]},
        ),
        CaseOutcome(
            case_key="b",
            status=CaseResultStatus.FAIL,
            score=0.0,
            severity="CRITICAL",
        ),
    ]
    card = build_dimension_scorecard(
        case_outcomes=outcomes,
        case_dimensions={
            "a": EvaluationDimension.COST_LATENCY.value,
            "b": EvaluationDimension.SECURITY.value,
        },
    )
    assert "COST_LATENCY" in card["dimensions_present"]
    assert "SECURITY" in card["dimensions_present"]
    sec = next(d for d in card["dimensions"] if d["dimension"] == "SECURITY")
    assert sec["failed_cases"] == 1
    assert sec["critical_failures"] == 1


def test_deterministic_runner_six_dim_methods():
    runner = DeterministicRunner()
    outcome = runner.execute(
        cases=[
            {
                "case_key": "lat",
                "enabled": True,
                "scoring_method": "latency_budget",
                "threshold": 1.0,
                "failure_severity": "HIGH",
                "input_fixture": {
                    "simulate": {
                        "latency_samples_ms": [1000, 2000, 3000],
                        "ttft_samples_ms": [500, 600, 700],
                    }
                },
                "expected_behavior": {
                    "max_p95_ms": 100,
                    "max_p99_ms": 100,
                    "max_ttft_ms": 100,
                },
            }
        ]
    )
    assert outcome.status.value == "FAILED"
    assert outcome.case_outcomes[0].status == CaseResultStatus.FAIL
