"""RAI-WP33: explainable risk scoring and agent/model/tool/data attribution."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from rai_gateway.registry.domain import AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.risk_intelligence.domain import RiskScopeType, RiskSeverity
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
from rai_gateway.risk_intelligence.risk_state import RiskStateService, level_from_score
from rai_gateway.risk_intelligence.scoring import (
    extract_attribution,
    points_for_severity,
    scoring_formula,
)
from rai_gateway.risk_intelligence.service import RiskIntelligenceService


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


def _system(registry: RegistryService):
    system = registry.create_ai_system(
        system_key=f"wp33-sys-{uuid.uuid4().hex[:8]}",
        name="WP33 Risk System",
        created_by="tester",
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    return system


def test_scoring_formula_is_transparent():
    formula = scoring_formula()
    assert formula["schema_version"] == "wp33.v1"
    assert formula["severity_weights"][RiskSeverity.HIGH.value] == 30
    assert formula["severity_weights"][RiskSeverity.CRITICAL.value] == 45
    assert set(formula["attribution_facets"]) == {"agent", "model", "tool", "data"}
    assert level_from_score(0, 0) == "NONE"
    assert level_from_score(50, 1) == "CRITICAL"
    assert points_for_severity("HIGH") == 30


def test_extract_attribution_from_signal_fields():
    agent_id = uuid.uuid4()
    signal = SimpleNamespace(
        agent_id=agent_id,
        dimensions={
            "model_id": "model-1",
            "model_name": "gpt-test",
            "data_source_id": "ds-9",
            "data_source_name": "kb",
        },
        payload={"tool_id": "tool-7", "tool_name": "send_email"},
    )
    attr = extract_attribution(signal)
    assert attr["agent"]["id"] == str(agent_id)
    assert attr["model"]["id"] == "model-1"
    assert attr["model"]["label"] == "gpt-test"
    assert attr["tool"]["id"] == "tool-7"
    assert attr["data"]["id"] == "ds-9"


def test_apply_signal_builds_attribution_and_scopes(db_session, registry):
    system = _system(registry)
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp33-agent-{uuid.uuid4().hex[:6]}",
        name="WP33 Agent",
        created_by="tester",
    )
    repo = RiskIntelligenceRepository(db_session)
    state_svc = RiskStateService(db_session)
    signal = repo.create_signal(
        ai_system_id=system.id,
        agent_id=agent.id,
        signal_type="UNSAFE_TOOL_INTENT",
        source_type="TEST",
        confidence=0.9,
        severity=RiskSeverity.HIGH.value,
        sensitivity="NORMAL",
        dimensions={
            "model_id": "mdl-42",
            "model_name": "demo-model",
            "data_source_id": "data-1",
            "data_source_name": "crm",
            "agent_name": "WP33 Agent",
        },
        payload={"tool_id": "tool-99", "tool_name": "export"},
        occurred_at=datetime.now(timezone.utc),
    )
    updated = state_svc.apply_signal(signal)
    db_session.commit()
    assert len(updated) >= 4  # AI_SYSTEM, AGENT, MODEL, TOOL, DATA

    scopes = {(s.scope_type, s.scope_id) for s in updated}
    assert (RiskScopeType.AI_SYSTEM.value, str(system.id)) in scopes
    assert (RiskScopeType.AGENT.value, str(agent.id)) in scopes
    assert (RiskScopeType.MODEL.value, "mdl-42") in scopes
    assert (RiskScopeType.TOOL.value, "tool-99") in scopes
    assert (RiskScopeType.DATA.value, "data-1") in scopes

    agent_state = next(s for s in updated if s.scope_type == RiskScopeType.AGENT.value)
    breakdown = agent_state.score_breakdown
    assert breakdown["schema_version"] == "wp33.v1"
    assert breakdown["score"] == 30
    assert "tool" in breakdown["attribution"]
    assert breakdown["attribution"]["tool"]["tool-99"]["points"] == 30
    assert breakdown["attribution"]["model"]["mdl-42"]["max_severity"] == "HIGH"
    assert any("HIGH" in d for d in breakdown["drivers"])

    explanation = state_svc.explain_state(agent_state.id)
    assert explanation["transparent"] is True
    assert explanation["score"] == 30
    facets = {f["facet"] for f in explanation["attribution_facets"]}
    assert {"agent", "model", "tool", "data"}.issubset(facets)


def test_empty_attribution_still_scores(db_session, registry):
    system = _system(registry)
    repo = RiskIntelligenceRepository(db_session)
    state_svc = RiskStateService(db_session)
    signal = repo.create_signal(
        ai_system_id=system.id,
        signal_type="MISSING_EVIDENCE",
        source_type="TEST",
        confidence=0.5,
        severity=RiskSeverity.LOW.value,
        sensitivity="NORMAL",
        dimensions={},
        payload={},
        occurred_at=datetime.now(timezone.utc),
    )
    updated = state_svc.apply_signal(signal)
    db_session.commit()
    system_state = next(
        s for s in updated if s.scope_type == RiskScopeType.AI_SYSTEM.value
    )
    assert system_state.cumulative_score == 8
    assert system_state.score_breakdown["attribution"]["tool"] == {}


def test_service_formula_and_attribution_rollup(db_session, registry):
    system = _system(registry)
    repo = RiskIntelligenceRepository(db_session)
    state_svc = RiskStateService(db_session)
    svc = RiskIntelligenceService(db_session)
    signal = repo.create_signal(
        ai_system_id=system.id,
        signal_type="MODEL_MISMATCH",
        source_type="TEST",
        confidence=1.0,
        severity=RiskSeverity.MEDIUM.value,
        sensitivity="NORMAL",
        dimensions={"model_id": "m1", "model_name": "m1-name"},
        payload={"tool_name": "search"},
        occurred_at=datetime.now(timezone.utc),
    )
    state_svc.apply_signal(signal)
    db_session.commit()

    formula = svc.scoring_formula()
    assert formula["score_cap"] == 100
    top = svc.top_risk_attribution(ai_system_id=system.id, limit=5)
    facets = {row["facet"] for row in top}
    assert "model" in facets
    assert "tool" in facets

    overview = svc.overview(system.id)
    assert overview["scoring_formula"]["schema_version"] == "wp33.v1"
    assert isinstance(overview["top_attribution"], list)


def test_explain_missing_state_raises(db_session):
    svc = RiskStateService(db_session)
    with pytest.raises(LookupError):
        svc.explain_state(uuid.uuid4())
