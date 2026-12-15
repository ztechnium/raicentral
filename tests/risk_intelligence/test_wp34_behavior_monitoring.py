"""RAI-WP34: runtime behavior monitoring — inputs/outputs/actions, findings, trends."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from rai_gateway.evidence.domain import ContentHandlingMode, EvidenceEventType
from rai_gateway.evidence.service import TrajectoryService
from rai_gateway.models.risk_intelligence import RiskSignal, RuntimeRiskFinding
from rai_gateway.risk_intelligence.behavior_monitoring import (
    BehaviorChannel,
    classify_event_type,
    list_behavior_channels,
)
from rai_gateway.risk_intelligence.service import RiskIntelligenceService


def _base_ids(runtime_stack):
    return {
        "ai_system_id": runtime_stack["system"].id,
        "agent_id": runtime_stack["agent"].id,
        "agent_version_id": runtime_stack["version"].id,
        "runtime_identity_id": runtime_stack["identity"].id,
    }


def test_channel_catalog_lists_input_output_action():
    catalog = list_behavior_channels()
    assert catalog["count"] == 3
    channels = [i["channel"] for i in catalog["items"]]
    assert channels == ["INPUT", "OUTPUT", "ACTION"]
    assert EvidenceEventType.PROMPT_OBSERVED.value in catalog["items"][0]["event_types"]
    assert (
        EvidenceEventType.AGENT_OUTPUT_OBSERVED.value
        in catalog["items"][1]["event_types"]
    )
    assert EvidenceEventType.ACTION_DENIED.value in catalog["items"][2]["event_types"]


def test_classify_event_types():
    assert classify_event_type("PROMPT_OBSERVED") == BehaviorChannel.INPUT
    assert classify_event_type("MODEL_RESPONSE_OBSERVED") == BehaviorChannel.OUTPUT
    assert classify_event_type("ACTION_ALLOWED") == BehaviorChannel.ACTION
    assert classify_event_type("SESSION_STARTED") is None  # negative: unmonitored
    assert classify_event_type("NOT_A_REAL_EVENT") is None


def test_observations_classify_channels(db_session, runtime_stack):
    traj_svc = TrajectoryService(db_session)
    base = _base_ids(runtime_stack)
    session = f"sess-wp34-{uuid.uuid4().hex[:8]}"
    traj_svc.ingest_client_observation(
        **base,
        event_type=EvidenceEventType.PROMPT_OBSERVED.value,
        client_type="sdk",
        hook_event="observe",
        observation_payload={"prompt": "hi"},
        client_session_id=session,
        correlation_id=f"corr-{uuid.uuid4().hex[:8]}",
        content_handling_mode=ContentHandlingMode.METADATA_ONLY.value,
    )
    traj_svc.ingest_client_observation(
        **base,
        event_type=EvidenceEventType.AGENT_OUTPUT_OBSERVED.value,
        client_type="sdk",
        hook_event="observe",
        observation_payload={"output": "ok"},
        client_session_id=session,
        correlation_id=f"corr-{uuid.uuid4().hex[:8]}",
        content_handling_mode=ContentHandlingMode.METADATA_ONLY.value,
    )
    traj_svc.ingest_client_observation(
        **base,
        event_type=EvidenceEventType.ACTION_DENIED.value,
        client_type="sdk",
        hook_event="observe",
        observation_payload={"decision": "DENY", "tool_name": "send_email"},
        client_session_id=session,
        correlation_id=f"corr-{uuid.uuid4().hex[:8]}",
        content_handling_mode=ContentHandlingMode.METADATA_ONLY.value,
    )

    svc = RiskIntelligenceService(db_session)
    channels = svc.list_behavior_channels()
    assert channels["count"] == 3

    obs = svc.list_behavior_observations(ai_system_id=runtime_stack["system"].id)
    by_channel = {i["channel"] for i in obs["items"]}
    assert {"INPUT", "OUTPUT", "ACTION"} <= by_channel

    inputs = svc.list_behavior_observations(
        ai_system_id=runtime_stack["system"].id, channel="INPUT"
    )
    assert inputs["count"] >= 1
    assert all(i["channel"] == "INPUT" for i in inputs["items"])

    with pytest.raises(ValueError, match="Unknown behavior channel"):
        svc.list_behavior_observations(channel="MAGIC")


def test_risk_trends_include_findings_and_signals(db_session, runtime_stack):
    traj_svc = TrajectoryService(db_session)
    base = _base_ids(runtime_stack)
    session = f"sess-wp34t-{uuid.uuid4().hex[:8]}"
    traj_svc.ingest_client_observation(
        **base,
        event_type=EvidenceEventType.TOOL_ATTEMPTED.value,
        client_type="sdk",
        hook_event="observe",
        observation_payload={"tool_name": "xfer"},
        client_session_id=session,
        correlation_id=f"corr-{uuid.uuid4().hex[:8]}",
        content_handling_mode=ContentHandlingMode.METADATA_ONLY.value,
    )

    now = datetime.now(timezone.utc)
    finding = RuntimeRiskFinding(
        ai_system_id=runtime_stack["system"].id,
        agent_id=runtime_stack["agent"].id,
        agent_version_id=runtime_stack["version"].id,
        runtime_identity_id=runtime_stack["identity"].id,
        finding_type="UNSAFE_TOOL_INTENT",
        severity="HIGH",
        title="test finding",
        status="OPEN",
    )
    signal = RiskSignal(
        ai_system_id=runtime_stack["system"].id,
        agent_id=runtime_stack["agent"].id,
        signal_type="REPEATED_DENIAL",
        source_type="RAI_AUTHORITATIVE",
        confidence=1.0,
        severity="MEDIUM",
        occurred_at=now,
    )
    db_session.add(finding)
    db_session.add(signal)
    db_session.commit()

    svc = RiskIntelligenceService(db_session)
    trends = svc.risk_trends(
        ai_system_id=runtime_stack["system"].id, window="24h", bucket="1h"
    )
    assert trends["schema"] == "rai.risk_trends.v1"
    assert trends["totals"]["actions"] >= 1
    assert trends["totals"]["findings"] >= 1
    assert trends["totals"]["findings_high_critical"] >= 1
    assert trends["totals"]["signals"] >= 1
    assert len(trends["series"]) >= 1

    # Negative: invalid window/bucket relationship
    with pytest.raises(ValueError, match="bucket must be"):
        svc.risk_trends(window="1h", bucket="24h")


def test_overview_includes_behavior_channels(db_session, runtime_stack):
    svc = RiskIntelligenceService(db_session)
    overview = svc.overview(runtime_stack["system"].id)
    assert "behavior_channels" in overview
    assert len(overview["behavior_channels"]) == 3
