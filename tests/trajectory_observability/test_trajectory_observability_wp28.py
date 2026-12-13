"""RAI-WP28 trajectory / session observability acceptance tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.evidence.audit_search import AuditSearchFilters, AuditSearchService
from rai_gateway.evidence.domain import ContentHandlingMode, EvidenceEventType
from rai_gateway.evidence.service import TrajectoryService
from rai_gateway.trajectory_observability import (
    CorrelationQuery,
    TrajectoryObservabilityService,
    annotate_session_span,
)
from rai_gateway.trajectory_observability.domain import ExportRedactionMode


def _base_ids(runtime_stack):
    return {
        "ai_system_id": runtime_stack["system"].id,
        "agent_id": runtime_stack["agent"].id,
        "agent_version_id": runtime_stack["version"].id,
        "runtime_identity_id": runtime_stack["identity"].id,
    }


@pytest.fixture(autouse=True)
def _otel_provider():
    provider = TracerProvider()
    trace.set_tracer_provider(provider)
    yield


def _seed_trajectory(
    db_session,
    runtime_stack,
    *,
    otel_trace: str,
    secret: str = "sk-live-abcdefghijklmnopqrstuvwxyz",
):
    svc = TrajectoryService(db_session)
    corr = f"corr-wp28-{uuid.uuid4().hex[:8]}"
    session = f"sess-wp28-{uuid.uuid4().hex[:8]}"
    trajectory = svc.ingest_client_observation(
        **_base_ids(runtime_stack),
        event_type=EvidenceEventType.PROMPT_OBSERVED.value,
        client_type="sdk",
        hook_event="observe",
        observation_payload={
            "prompt": "hello",
            "api_key": secret,
            "authorization": f"Bearer {secret}",
        },
        conversation_id=f"conv-wp28-{uuid.uuid4().hex[:6]}",
        client_session_id=session,
        correlation_id=corr,
        generation_id=f"gen-wp28-{uuid.uuid4().hex[:6]}",
        content_handling_mode=ContentHandlingMode.REDACTED.value,
    )
    events = svc.list_events(trajectory.id)
    assert events
    events[0].trace_id = otel_trace
    db_session.commit()
    db_session.refresh(trajectory)
    return trajectory, corr, session, otel_trace


def test_resolve_by_session_correlation_and_trace(db_session, runtime_stack):
    otel = uuid.uuid4().hex
    trajectory, corr, session, _ = _seed_trajectory(
        db_session, runtime_stack, otel_trace=otel
    )
    svc = TrajectoryObservabilityService(db_session)

    by_session = svc.resolve(CorrelationQuery(client_session_id=session))
    assert by_session["count"] == 1
    assert by_session["items"][0]["trajectory_id"] == str(trajectory.id)
    assert "client_session_id" in by_session["items"][0]["matched_by"]

    by_corr = svc.resolve(CorrelationQuery(correlation_id=corr))
    assert by_corr["count"] == 1

    by_key = svc.resolve(CorrelationQuery(session_key=trajectory.session_key))
    assert by_key["count"] == 1

    by_trace = svc.resolve(CorrelationQuery(otel_trace_id=otel))
    assert by_trace["count"] == 1
    assert otel in by_trace["items"][0]["otel_trace_ids"]


def test_resolve_empty_keys_fail_closed(db_session):
    svc = TrajectoryObservabilityService(db_session)
    with pytest.raises(RaiException) as exc:
        svc.resolve(CorrelationQuery())
    assert exc.value.error_code == ErrorCode.INVALID_REQUEST


def test_resolve_unknown_trace_returns_empty(db_session, runtime_stack):
    _seed_trajectory(db_session, runtime_stack, otel_trace=uuid.uuid4().hex)
    svc = TrajectoryObservabilityService(db_session)
    result = svc.resolve(CorrelationQuery(otel_trace_id="0" * 32))
    assert result["count"] == 0
    assert result["items"] == []


def test_audit_search_by_trace_id(db_session, runtime_stack):
    otel = uuid.uuid4().hex
    trajectory, _, _, _ = _seed_trajectory(db_session, runtime_stack, otel_trace=otel)
    now = datetime.now(timezone.utc)
    payload = AuditSearchService(db_session).search(
        filters=AuditSearchFilters(
            date_from=now - timedelta(hours=24),
            date_to=now + timedelta(minutes=1),
            entity_types=("EVIDENCE_EVENT",),
            trace_id=otel,
        ),
        limit=25,
    )
    assert any(
        item.get("trajectory_id") == str(trajectory.id) for item in payload["items"]
    )


def test_otel_bridge_annotates_recording_span():
    tracer = trace.get_tracer("rai.wp28.test")
    with tracer.start_as_current_span("wp28-test") as span:
        attrs = annotate_session_span(
            trajectory_id=uuid.uuid4(),
            session_key="sess:demo",
            correlation_id="corr-demo",
            client_session_id="client-demo",
        )
        assert attrs["rai.session_key"] == "sess:demo"
        assert span.attributes["rai.session_key"] == "sess:demo"


def test_export_redacts_secrets_even_with_content(db_session, runtime_stack):
    secret = "sk-live-abcdefghijklmnopqrstuvwxyz012345"
    trajectory, _, _, _ = _seed_trajectory(
        db_session, runtime_stack, otel_trace=uuid.uuid4().hex, secret=secret
    )
    export = TrajectoryObservabilityService(db_session).export_trajectory(
        trajectory.id,
        content_export_allowed=True,
        redaction_mode=ExportRedactionMode.SECRETS_ONLY.value,
    )
    assert export["schema_version"] == "wp28.observability.v1"
    assert export["redaction"]["secrets_scrubbed"] is True
    blob = str(export)
    assert secret not in blob
    assert "Bearer " not in blob or "[REDACTED]" in blob
    assert export["content_access"] == "ALLOWED"


def test_export_without_content_permission_strips_bodies(db_session, runtime_stack):
    trajectory, _, _, _ = _seed_trajectory(
        db_session, runtime_stack, otel_trace=uuid.uuid4().hex
    )
    export = TrajectoryObservabilityService(db_session).export_trajectory(
        trajectory.id,
        content_export_allowed=False,
    )
    assert export["content_access"] == "DENIED"
    assert export["redaction"]["mode"] == ExportRedactionMode.METADATA_ONLY.value
    events = export.get("trajectory", {}).get("events") or []
    for event in events:
        payload = event.get("payload") or {}
        assert "prompt" not in payload


def test_docs_exist():
    root = Path(__file__).resolve().parents[2]
    docs = root / "docs" / "developer" / "TRAJECTORY_OBSERVABILITY.md"
    text = docs.read_text(encoding="utf-8").lower()
    assert docs.is_file()
    assert "opentelemetry" in text
    assert "redaction" in text
    assert "export" in text
    assert "correlation" in text or "session" in text
