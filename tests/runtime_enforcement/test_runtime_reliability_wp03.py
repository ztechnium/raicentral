"""RAI-WP03: replay rejection, idempotency, timeout/retry, duplicate prevention."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt
from rai_gateway.runtime_enforcement.adapters.base import RuntimeAdapterRegistry
from rai_gateway.runtime_enforcement.domain import (
    ClientExecutionReport,
    EnforcementDecisionType,
    ExecutionStatus,
    RuntimeActionRequest,
    RuntimeActionTarget,
    RuntimeEnforcementReasonCode,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService
from runtime_enforcement.fakes import FakeAdapter

ROOT = Path(__file__).resolve().parents[2]
RELIABILITY_DOC = ROOT / "docs" / "operations" / "RUNTIME_RELIABILITY.md"


def _request(stack, **kwargs) -> RuntimeActionRequest:
    defaults = {
        "integration_type": "mcp",
        "integration_id": stack["mcp"].id,
        "tool_id": stack["submit_tool"].id,
        "target": RuntimeActionTarget(type="PurchaseOrder"),
        "parameters": {"supplier": "SUP-104", "amount": 50000, "currency": "EGP"},
        "delegation_id": stack["delegation"].id,
    }
    defaults.update(kwargs)
    return RuntimeActionRequest(**defaults)


def _svc(db_session, fake_adapter: FakeAdapter) -> RuntimeEnforcementService:
    return RuntimeEnforcementService(
        db_session, adapter_registry=RuntimeAdapterRegistry([fake_adapter])
    )


def test_reliability_doc_covers_four_guarantees() -> None:
    text = RELIABILITY_DOC.read_text(encoding="utf-8").lower()
    for needle in (
        "replay",
        "idempotency",
        "timeout",
        "retry",
        "duplicate",
        "unknown",
        "conflict",
    ):
        assert needle in text


def test_digest_mismatch_replay_rejected_without_downstream(
    db_session, runtime_stack, fake_adapter
) -> None:
    svc = _svc(db_session, fake_adapter)
    secret = runtime_stack["credential_secret"]
    key = f"wp03-digest-{uuid.uuid4().hex}"

    first = svc.enforce_and_execute(
        _request(runtime_stack, idempotency_key=key),
        credential_secret=secret,
    )
    assert first.allowed is True
    assert fake_adapter.invocation_count == 1

    mismatched = svc.enforce_and_execute(
        _request(
            runtime_stack,
            idempotency_key=key,
            parameters={"supplier": "OTHER", "amount": 1, "currency": "EGP"},
        ),
        credential_secret=secret,
    )
    assert mismatched.allowed is False
    assert (
        mismatched.reason_code
        == RuntimeEnforcementReasonCode.DUPLICATE_RUNTIME_ACTION.value
    )
    assert fake_adapter.invocation_count == 1


def test_idempotent_replay_prevents_duplicate_downstream(
    db_session, runtime_stack, fake_adapter
) -> None:
    svc = _svc(db_session, fake_adapter)
    secret = runtime_stack["credential_secret"]
    key = f"wp03-idem-{uuid.uuid4().hex}"
    req = _request(runtime_stack, idempotency_key=key)

    first = svc.enforce_and_execute(req, credential_secret=secret)
    second = svc.enforce_and_execute(req, credential_secret=secret)

    assert first.allowed is True
    assert second.receipt_id == first.receipt_id
    assert fake_adapter.invocation_count == 1


def test_inflight_started_retry_does_not_reinvoke(
    db_session, runtime_stack, fake_adapter
) -> None:
    """Client timeout + retry while STARTED must not double-fire downstream."""
    svc = _svc(db_session, fake_adapter)
    secret = runtime_stack["credential_secret"]
    key = f"wp03-started-{uuid.uuid4().hex}"
    req = _request(runtime_stack, idempotency_key=key)

    deferred = svc.authorize_for_gateway_execution(req, credential_secret=secret)
    assert deferred.allowed is True
    assert deferred.execution_status == ExecutionStatus.STARTED.value
    assert fake_adapter.invocation_count == 0

    replay = svc.enforce_and_execute(req, credential_secret=secret)
    assert replay.receipt_id == deferred.receipt_id
    assert fake_adapter.invocation_count == 0


def test_conflicting_terminal_report_rejected(
    db_session, runtime_stack, fake_adapter
) -> None:
    svc = _svc(db_session, fake_adapter)
    secret = runtime_stack["credential_secret"]
    key = f"wp03-conflict-{uuid.uuid4().hex}"

    deferred = svc.authorize_for_gateway_execution(
        _request(runtime_stack, idempotency_key=key),
        credential_secret=secret,
    )
    assert deferred.receipt_id is not None

    ok = svc.report_execution_result(
        ClientExecutionReport(
            enforcement_receipt_id=deferred.receipt_id,
            status=ExecutionStatus.SUCCEEDED.value,
            safe_result_metadata={"ok": True},
        ),
        runtime_identity_id=runtime_stack["identity"].id,
    )
    assert ok.execution_status == ExecutionStatus.SUCCEEDED.value

    conflict = svc.report_execution_result(
        ClientExecutionReport(
            enforcement_receipt_id=deferred.receipt_id,
            status=ExecutionStatus.FAILED.value,
            safe_result_metadata={"ok": False},
        ),
        runtime_identity_id=runtime_stack["identity"].id,
    )
    assert conflict.allowed is False
    assert (
        conflict.reason_code
        == RuntimeEnforcementReasonCode.EXECUTION_REPORT_CONFLICT.value
    )
    assert conflict.execution_status == ExecutionStatus.SUCCEEDED.value

    receipt = (
        db_session.query(RuntimeEnforcementReceipt)
        .filter(RuntimeEnforcementReceipt.id == deferred.receipt_id)
        .one()
    )
    assert receipt.execution_status == ExecutionStatus.SUCCEEDED.value


def test_stale_started_ages_to_unknown_without_inventing_success(
    db_session, runtime_stack, fake_adapter
) -> None:
    svc = _svc(db_session, fake_adapter)
    secret = runtime_stack["credential_secret"]
    key = f"wp03-stale-{uuid.uuid4().hex}"

    deferred = svc.authorize_for_gateway_execution(
        _request(runtime_stack, idempotency_key=key),
        credential_secret=secret,
    )
    receipt = (
        db_session.query(RuntimeEnforcementReceipt)
        .filter(RuntimeEnforcementReceipt.id == deferred.receipt_id)
        .one()
    )
    receipt.started_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.commit()

    count = svc.mark_stale_pending_reports(older_than_seconds=3600)
    assert count >= 1
    db_session.refresh(receipt)
    assert receipt.execution_status == ExecutionStatus.UNKNOWN.value
    assert receipt.enforcement_decision == EnforcementDecisionType.ALLOW.value
    assert fake_adapter.invocation_count == 0
