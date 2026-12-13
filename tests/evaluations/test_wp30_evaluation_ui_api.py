"""RAI-WP30: human-decision API helpers, runner catalog, published immutability."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.evaluations.errors import SuiteImmutableError
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.registry.service import RegistryService


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


def _system(registry: RegistryService):
    return registry.create_ai_system(
        system_key=f"wp30-sys-{uuid.uuid4().hex[:8]}",
        name="WP30 Eval System",
        created_by="tester",
    )


def test_list_supported_runners_marks_live(db_session):
    svc = EvaluationService(db_session)
    catalog = svc.list_supported_runners()
    types = {i["runner_type"]: i for i in catalog["items"]}
    assert "DETERMINISTIC" in types
    assert types["DETERMINISTIC"]["live_assurance"] is False
    assert "HUMAN_REVIEW" in types
    assert types["HUMAN_REVIEW"]["live_assurance"] is True
    assert "MODEL_JUDGE" in catalog["live_assurance_runner_types"]


def test_set_human_decision_on_draft_case(db_session, registry):
    system = _system(registry)
    svc = EvaluationService(db_session)
    suite = svc.create_suite(
        ai_system_id=system.id,
        suite_key="hr-ui",
        name="Human review suite",
        category="QUALITY",
        created_by="tester",
        runner_type="HUMAN_REVIEW",
    )
    case = svc.add_case(
        uuid.UUID(suite["id"]),
        case_key="c1",
        name="Case 1",
        input_fixture={},
        expected_behavior={},
    )
    updated = svc.set_case_human_decision(
        uuid.UUID(suite["id"]),
        uuid.UUID(case["id"]),
        passed=True,
        reviewer="alice@example.com",
        explanation="Looks good",
    )
    decision = updated["input_fixture"]["human_decision"]
    assert decision["pass"] is True
    assert decision["reviewer"] == "alice@example.com"
    assert decision["explanation"] == "Looks good"


def test_set_human_decision_rejects_published(db_session, registry):
    system = _system(registry)
    svc = EvaluationService(db_session)
    suite = svc.create_suite(
        ai_system_id=system.id,
        suite_key="hr-pub",
        name="Published HR",
        category="QUALITY",
        created_by="tester",
        runner_type="HUMAN_REVIEW",
    )
    case = svc.add_case(
        uuid.UUID(suite["id"]),
        case_key="c1",
        name="Case 1",
        input_fixture={"human_decision": {"pass": True}},
        expected_behavior={},
    )
    svc.publish_suite(uuid.UUID(suite["id"]))
    with pytest.raises(SuiteImmutableError):
        svc.set_case_human_decision(
            uuid.UUID(suite["id"]),
            uuid.UUID(case["id"]),
            passed=False,
            reviewer="bob",
        )
