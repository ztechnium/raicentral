"""RAI-WP29 prompt capture and version attribution acceptance tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.evidence.domain import EvidenceEventType
from rai_gateway.evidence.service import TrajectoryService
from rai_gateway.models.database import Prompt, PromptVersion
from rai_gateway.models.evidence import EvidenceEvent
from rai_gateway.models.prompt_capture import PromptCaptureRecord
from rai_gateway.prompt_capture.attribution import fingerprint_prompt_text
from rai_gateway.prompt_capture.domain import AttributionMethod
from rai_gateway.prompt_capture.service import PromptCaptureService
from rai_gateway.registry.service import RegistryService
from rai_gateway.runtime_enforcement.adapters.base import RuntimeAdapterRegistry
from rai_gateway.runtime_enforcement.domain import (
    ExecutionSource,
    RuntimeActionRequest,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService
from runtime_enforcement.fakes import FakeAdapter


def _authorize_tool(db_session, runtime_stack, fake_adapter: FakeAdapter):
    svc = RuntimeEnforcementService(
        db_session, adapter_registry=RuntimeAdapterRegistry([fake_adapter])
    )
    request = RuntimeActionRequest(
        integration_type="mcp",
        integration_id=runtime_stack["mcp"].id,
        tool_id=runtime_stack["submit_tool"].id,
        parameters={"q": "wp29"},
        delegation_id=runtime_stack["delegation"].id,
        correlation_id=f"corr-wp29-{uuid.uuid4().hex[:8]}",
        client_context={
            "client_type": "cursor",
            "hook_event": "beforeMCPExecution",
            "conversation_id": f"conv-wp29-{uuid.uuid4().hex[:6]}",
        },
        execution_source=ExecutionSource.RAI_EXECUTED.value,
    )
    result = svc.enforce_and_execute(
        request, credential_secret=runtime_stack["credential_secret"]
    )
    assert result.receipt_id
    return result.receipt_id


def _capture_for_receipt(db_session, receipt_id):
    traj = TrajectoryService(db_session).project_receipt(receipt_id)
    assert traj is not None
    record = (
        db_session.query(PromptCaptureRecord)
        .filter(PromptCaptureRecord.trajectory_id == traj.id)
        .one()
    )
    event = (
        db_session.query(EvidenceEvent)
        .filter(
            EvidenceEvent.trajectory_id == traj.id,
            EvidenceEvent.event_type == EvidenceEventType.PROMPT_OBSERVED.value,
        )
        .one()
    )
    return traj, record, event


def _seed_catalog(db_session, *, prompt_id: str, template: str, version: int = 1):
    db_session.add(
        Prompt(
            prompt_id=prompt_id,
            name=f"WP29 {prompt_id}",
            domain="testing",
            description="WP29 catalog prompt",
            status="active",
            owner_system_id="wp29",
        )
    )
    db_session.add(
        PromptVersion(
            prompt_id=prompt_id,
            version=version,
            status="active",
            template=template,
            required_vars_schema={"type": "object"},
            expected_output_schema=None,
            model_policy={"provider": "openai", "default_model": "gpt-4o-mini"},
            policy_version="v1",
            created_by="tester",
        )
    )
    db_session.commit()


def test_opt_in_required_no_capture_without_policy(
    db_session, runtime_stack, fake_adapter
):
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    traj_svc = TrajectoryService(db_session)
    traj_svc.record_gateway_content(receipt_id, prompt="hello", response="world")
    db_session.commit()
    traj = traj_svc.project_receipt(receipt_id)
    events = (
        db_session.query(EvidenceEvent)
        .filter(
            EvidenceEvent.trajectory_id == traj.id,
            EvidenceEvent.event_type == EvidenceEventType.PROMPT_OBSERVED.value,
        )
        .all()
    )
    assert events == []
    captured = db_session.query(PromptCaptureRecord).filter(
        PromptCaptureRecord.trajectory_id == traj.id
    )
    assert captured.count() == 0


def test_opt_in_creates_capture_with_agent_version_link(
    db_session, runtime_stack, fake_adapter
):
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "REDACTED", "retention_days": 7},
    )
    traj_svc = TrajectoryService(db_session)
    traj_svc.record_gateway_content(
        receipt_id,
        prompt="what is RAI governance?",
        response=None,
        model="test-model",
    )
    db_session.commit()

    _, record, _ = _capture_for_receipt(db_session, receipt_id)
    assert record.capture_opted_in is True
    assert record.agent_version_id == runtime_stack["version"].id
    assert record.agent_id == runtime_stack["agent"].id
    assert record.attribution_method == AttributionMethod.AGENT_VERSION_ONLY.value
    assert record.retention_days == 7
    assert record.eligible_for_purge_at is not None
    assert record.prompt_id is None


def test_explicit_catalog_version_link(db_session, runtime_stack, fake_adapter):
    template = "Explain RaiCentral governance for {topic}"
    _seed_catalog(db_session, prompt_id="wp29_explicit", template=template)
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "REDACTED", "link_prompt_catalog": True},
    )
    TrajectoryService(db_session).record_gateway_content(
        receipt_id,
        prompt=template,
        response=None,
        prompt_id="wp29_explicit",
        prompt_version=1,
    )
    db_session.commit()

    _, record, _ = _capture_for_receipt(db_session, receipt_id)
    assert record.attribution_method == AttributionMethod.EXPLICIT.value
    assert record.prompt_id == "wp29_explicit"
    assert record.prompt_version == 1
    assert record.template_fingerprint == fingerprint_prompt_text(template)


def test_fingerprint_catalog_match(db_session, runtime_stack, fake_adapter):
    template = "Fingerprint unique WP29 template alpha"
    _seed_catalog(db_session, prompt_id="wp29_fp", template=template)
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "FULL", "link_prompt_catalog": True},
    )
    TrajectoryService(db_session).record_gateway_content(
        receipt_id,
        prompt=template,
        response=None,
    )
    db_session.commit()

    _, record, _ = _capture_for_receipt(db_session, receipt_id)
    assert record.attribution_method == AttributionMethod.FINGERPRINT.value
    assert record.prompt_id == "wp29_fp"
    assert record.prompt_version == 1


def test_unknown_catalog_ids_fail_closed(db_session, runtime_stack, fake_adapter):
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "REDACTED"},
    )
    TrajectoryService(db_session).record_gateway_content(
        receipt_id,
        prompt="unlinked prompt body",
        response=None,
        prompt_id="does_not_exist",
        prompt_version=99,
    )
    db_session.commit()

    _, record, _ = _capture_for_receipt(db_session, receipt_id)
    assert record.attribution_method == AttributionMethod.AGENT_VERSION_ONLY.value
    assert record.prompt_id is None
    assert record.prompt_version is None
    assert record.agent_version_id == runtime_stack["version"].id


def test_redaction_scrubs_secrets_on_capture(db_session, runtime_stack, fake_adapter):
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "REDACTED"},
    )
    secret = "sk-abcdefghijklmnopqrstuvwxyz123456"
    TrajectoryService(db_session).record_gateway_content(
        receipt_id,
        prompt=f"help me with key={secret}",
        response=None,
    )
    db_session.commit()

    _, record, event = _capture_for_receipt(db_session, receipt_id)
    assert secret not in (event.payload or {}).get("prompt", "")
    assert "help me with key=" in (event.payload or {}).get("prompt", "")
    assert record.redaction_status in {"APPLIED", "REDACTED", "NOT_REQUIRED"}


def test_retention_purge_keeps_attribution_legal_hold_blocks(
    db_session, runtime_stack, fake_adapter
):
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "REDACTED", "retention_days": 0},
    )
    TrajectoryService(db_session).record_gateway_content(
        receipt_id,
        prompt="purge me soon",
        response=None,
        prompt_id=None,
    )
    db_session.commit()

    traj, record, _ = _capture_for_receipt(db_session, receipt_id)
    # Force eligibility in the past.
    record.eligible_for_purge_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.commit()

    traj.legal_hold = True
    db_session.commit()

    svc = PromptCaptureService(db_session)
    with pytest.raises(Exception) as exc:
        svc.purge_content(record.id, actor="tester")
    assert "LEGAL_HOLD" in str(exc.value)

    traj.legal_hold = False
    db_session.commit()

    result = svc.purge_content(record.id, actor="tester")
    db_session.commit()
    assert result["attribution_retained"] is True
    assert result["agent_version_id"] == str(runtime_stack["version"].id)

    db_session.refresh(record)
    assert record.content_purged_at is not None
    event = (
        db_session.query(EvidenceEvent)
        .filter(EvidenceEvent.id == record.evidence_event_id)
        .one()
    )
    assert (event.payload or {}).get("prompt") is None
    assert (event.payload or {}).get("content_purged") is True
    # Attribution metadata retained on the capture record.
    assert record.agent_version_id == runtime_stack["version"].id
    assert record.attribution_method == AttributionMethod.AGENT_VERSION_ONLY.value


def test_observed_prompt_serializer_includes_version_fields(
    db_session, runtime_stack, fake_adapter
):
    _seed_catalog(
        db_session,
        prompt_id="wp29_ser",
        template="Serializer catalog body",
    )
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "REDACTED"},
    )
    TrajectoryService(db_session).record_gateway_content(
        receipt_id,
        prompt="Serializer catalog body",
        response=None,
        prompt_id="wp29_ser",
        prompt_version=1,
    )
    db_session.commit()

    _, _, event = _capture_for_receipt(db_session, receipt_id)
    summary = TrajectoryService(db_session).serialize_observed_prompt_summary(event)
    assert summary["agent_version_id"] == str(runtime_stack["version"].id)
    assert summary["prompt_id"] == "wp29_ser"
    assert summary["prompt_version"] == 1
    assert summary["attribution_method"] == AttributionMethod.EXPLICIT.value
    assert summary["capture_record_id"]


def test_list_records_and_attribution_api_shape(
    db_session, runtime_stack, fake_adapter
):
    receipt_id = _authorize_tool(db_session, runtime_stack, fake_adapter)
    RegistryService(db_session).set_content_capture(
        runtime_stack["version"].id,
        {"prompt": "HASH_ONLY", "retention_days": 14},
    )
    TrajectoryService(db_session).record_gateway_content(
        receipt_id,
        prompt="hash only body",
        response=None,
    )
    db_session.commit()

    svc = PromptCaptureService(db_session)
    rows = svc.list_records(agent_version_id=runtime_stack["version"].id)
    assert len(rows) == 1
    serialized = svc.serialize(rows[0])
    assert serialized["retention_days"] == 14
    assert serialized["capture_opted_in"] is True

    attribution = svc.attribution_for_event(rows[0].evidence_event_id)
    assert attribution is not None
    assert attribution["agent_version_id"] == str(runtime_stack["version"].id)


def test_docs_exist():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    doc = root / "docs" / "developer" / "PROMPT_CAPTURE.md"
    assert doc.is_file()
    text = doc.read_text(encoding="utf-8")
    assert "opt in" in text.lower() or "opt-in" in text.lower()
    assert "retention" in text.lower()
    assert "redaction" in text.lower()
    assert "version" in text.lower()
