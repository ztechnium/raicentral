"""RAI-WP35: rule-based threshold/frequency anomalies and draft recommendations."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.evidence.domain import ContentHandlingMode, EvidenceEventType
from rai_gateway.evidence.service import TrajectoryService
from rai_gateway.models.risk_intelligence import RiskMonitorRule
from rai_gateway.risk_intelligence.behavior_anomalies import (
    BEHAVIOR_ANOMALY_RULES,
    list_anomaly_rules,
)
from rai_gateway.risk_intelligence.domain import RecommendationType
from rai_gateway.risk_intelligence.recommendations import RecommendationService
from rai_gateway.risk_intelligence.service import RiskIntelligenceService


def _base_ids(runtime_stack):
    return {
        "ai_system_id": runtime_stack["system"].id,
        "agent_id": runtime_stack["agent"].id,
        "agent_version_id": runtime_stack["version"].id,
        "runtime_identity_id": runtime_stack["identity"].id,
    }


def _emit_denies(db_session, runtime_stack, count: int) -> None:
    traj_svc = TrajectoryService(db_session)
    base = _base_ids(runtime_stack)
    session = f"sess-wp35-{uuid.uuid4().hex[:8]}"
    for i in range(count):
        traj_svc.ingest_client_observation(
            **base,
            event_type=EvidenceEventType.ACTION_DENIED.value,
            client_type="sdk",
            hook_event="observe",
            observation_payload={"decision": "DENY", "tool_name": "send_email"},
            client_session_id=session,
            correlation_id=f"corr-{uuid.uuid4().hex[:8]}-{i}",
            content_handling_mode=ContentHandlingMode.METADATA_ONLY.value,
        )


def test_anomaly_rule_catalog_lists_threshold_frequency_detectors():
    catalog = list_anomaly_rules()
    assert catalog["schema"] == "rai.anomaly_rules.v1"
    assert catalog["count"] == len(BEHAVIOR_ANOMALY_RULES)
    assert catalog["count"] >= 5
    rule_ids = {i["rule_id"] for i in catalog["items"]}
    assert "behavior.action.deny_frequency" in rule_ids
    assert "behavior.input.event_frequency" in rule_ids
    for item in catalog["items"]:
        assert item["auto_policy_change"] is False
        assert item["threshold"] > 0
        assert item["window_seconds"] > 0
        assert item["channel"] in {"INPUT", "OUTPUT", "ACTION"}
        assert item["metric"] in {"EVENT_COUNT", "DENY_COUNT", "DENY_RATE"}


def test_deny_frequency_above_threshold_creates_finding_and_recommendation(
    db_session, runtime_stack
):
    system = runtime_stack["system"]
    _emit_denies(db_session, runtime_stack, count=12)
    db_session.commit()

    svc = RiskIntelligenceService(db_session)
    result = svc.evaluate_anomaly_rules(
        ai_system_id=system.id,
        rule_ids=["behavior.action.deny_frequency"],
        emit_recommendations=True,
    )
    assert result["auto_policy_change"] is False
    assert result["triggered_count"] == 1
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["finding_type"] == "BEHAVIOR_DENY_FREQUENCY"
    expl = finding["explanation"]
    assert expl["schema"] == "rai.behavior_anomaly.v1"
    assert expl["observed_value"] >= 10
    assert expl["threshold"] == 10.0
    assert expl["auto_policy_change"] is False

    assert len(result["recommendations"]) == 1
    rec = result["recommendations"][0]
    assert rec["recommendation_type"] == RecommendationType.MONITOR_RULE.value
    assert rec["would_enable_on_accept"] is False
    assert rec["proposed_rule"].get("enabled") is False


def test_below_threshold_does_not_create_finding(db_session, runtime_stack):
    system = runtime_stack["system"]
    _emit_denies(db_session, runtime_stack, count=3)
    db_session.commit()

    svc = RiskIntelligenceService(db_session)
    result = svc.evaluate_anomaly_rules(
        ai_system_id=system.id,
        rule_ids=["behavior.action.deny_frequency"],
        emit_recommendations=True,
    )
    assert result["triggered_count"] == 0
    assert result["findings"] == []
    assert result["recommendations"] == []
    evaluation = result["evaluations"][0]
    assert evaluation["triggered"] is False
    assert evaluation["observed_value"] == 3.0


def test_accept_recommendation_creates_disabled_monitor_rule(db_session, runtime_stack):
    system = runtime_stack["system"]
    _emit_denies(db_session, runtime_stack, count=11)
    db_session.commit()

    svc = RiskIntelligenceService(db_session)
    result = svc.evaluate_anomaly_rules(
        ai_system_id=system.id,
        rule_ids=["behavior.action.deny_frequency"],
    )
    rec_id = uuid.UUID(result["recommendations"][0]["id"])
    accepted = svc.accept_recommendation(rec_id, actor="tester@example.com")
    assert accepted["enabled"] is False
    assert accepted["auto_policy_change"] is False
    draft_id = uuid.UUID(accepted["draft_rule_id"])
    rule = (
        db_session.query(RiskMonitorRule).filter(RiskMonitorRule.id == draft_id).one()
    )
    assert rule.enabled is False
    assert rule.ai_system_id == system.id


def test_dry_run_does_not_persist_findings(db_session, runtime_stack):
    system = runtime_stack["system"]
    _emit_denies(db_session, runtime_stack, count=15)
    db_session.commit()

    svc = RiskIntelligenceService(db_session)
    result = svc.evaluate_anomaly_rules(
        ai_system_id=system.id,
        rule_ids=["behavior.action.deny_frequency"],
        dry_run=True,
    )
    assert result["dry_run"] is True
    assert result["triggered_count"] == 1
    assert result["findings"] == []
    listed = svc.list_anomalies(ai_system_id=system.id, limit=50)
    assert not any(f.get("finding_type") == "BEHAVIOR_DENY_FREQUENCY" for f in listed)


def test_unknown_rule_id_raises(db_session, runtime_stack):
    svc = RiskIntelligenceService(db_session)
    with pytest.raises(ValueError, match="Unknown anomaly rule"):
        svc.evaluate_anomaly_rules(
            ai_system_id=runtime_stack["system"].id,
            rule_ids=["behavior.not.a.real.rule"],
        )


def test_missing_ai_system_raises(db_session):
    svc = RiskIntelligenceService(db_session)
    with pytest.raises(LookupError):
        svc.evaluate_anomaly_rules(ai_system_id=uuid.uuid4())


def test_recommendation_serialize_marks_no_auto_policy(db_session, runtime_stack):
    system = runtime_stack["system"]
    _emit_denies(db_session, runtime_stack, count=11)
    db_session.commit()
    svc = RiskIntelligenceService(db_session)
    result = svc.evaluate_anomaly_rules(
        ai_system_id=system.id,
        rule_ids=["behavior.action.deny_frequency"],
    )
    recs = RecommendationService(db_session)
    row = recs._repo.get_recommendation(uuid.UUID(result["recommendations"][0]["id"]))
    serialized = RecommendationService.serialize(row)
    assert serialized["status"] == "NEW"
    assert serialized["proposed_rule"]["enabled"] is False
