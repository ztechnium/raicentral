"""Runtime decisions and admin actions reach the audit chain and the SIEM outbox."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from rai_gateway.audit_integrity.sealing import AuditSealer, verify_recent
from rai_gateway.core.config import settings
from rai_gateway.models.audit_integrity import AuditCheckpoint, AuditTrailEntry
from rai_gateway.models.database import AdminAudit
from rai_gateway.models.siem_export import SiemExportOutbox
from rai_gateway.runtime_enforcement.domain import (
    RuntimeActionRequest,
    RuntimeActionTarget,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService
from rai_gateway.workers.runtime_events import run_once
from runtime_enforcement_fixtures import *  # noqa: F403


@pytest.fixture(autouse=True)
def _clean(db_session):
    for model in (AuditCheckpoint, AuditTrailEntry, SiemExportOutbox):
        db_session.query(model).delete()
    db_session.execute(
        text(
            "UPDATE runtime_enforcement_receipts SET decision_sealed_at = now(),"
            " execution_sealed_at = now()"
        )
    )
    db_session.execute(text("UPDATE admin_audit SET sealed_at = now()"))
    db_session.commit()


def _act(db_session, stack, adapter_registry):
    result = RuntimeEnforcementService(
        db_session, adapter_registry=adapter_registry
    ).enforce_and_execute(
        RuntimeActionRequest(
            integration_type="mcp",
            integration_id=stack["mcp"].id,
            tool_id=stack["submit_tool"].id,
            target=RuntimeActionTarget(type="PurchaseOrder"),
            parameters={"supplier": "SECRET-SUPPLIER"},
            delegation_id=stack["delegation"].id,
        ),
        credential_secret=stack["credential_secret"],
    )
    db_session.commit()
    return result


def _types(db_session):
    return [
        e.event_type
        for e in db_session.query(AuditTrailEntry).order_by(AuditTrailEntry.seq)
    ]


def test_worker_seals_each_event_once_and_exports_it(
    db_session, runtime_stack, adapter_registry
) -> None:
    db_session.query(AdminAudit).filter(AdminAudit.sealed_at.is_(None)).delete()
    result = _act(db_session, runtime_stack, adapter_registry)
    db_session.add(
        AdminAudit(
            admin_event_id=uuid.uuid4(),
            trace_id="t",
            actor_user_id="ada",
            actor_role="ORGANIZATION_ADMIN",
            action="guardrail.configured",
            target={"template_key": "pii"},
        )
    )
    db_session.commit()

    assert run_once(db_session)["audit_sealed"] >= 3
    types = _types(db_session)
    assert types.count("runtime.decision") == 1
    assert types.count("runtime.execution") == 1
    assert "admin.action" in types
    assert run_once(db_session)["audit_sealed"] == 0

    decision = (
        db_session.query(AuditTrailEntry).filter_by(event_type="runtime.decision").one()
    )
    assert decision.resource_ref == f"receipt:{result.receipt_id}"
    assert decision.actor == f"runtime_identity:{runtime_stack['identity'].id}"
    assert "SECRET-SUPPLIER" not in str(decision.payload)
    assert db_session.query(SiemExportOutbox).count() == len(types)

    db_session.expire_all()
    status = verify_recent(db_session)
    assert status["ok"] is True, status
    assert status["pending"] == 0 and status["checkpoints_verified"] == 1


@pytest.mark.parametrize("zone", ["UTC", "Africa/Cairo"])
def test_verification_survives_the_database_time_zone(
    db_session, runtime_stack, adapter_registry, zone
) -> None:
    _act(db_session, runtime_stack, adapter_registry)
    run_once(db_session)
    db_session.expire_all()
    db_session.execute(text(f"SET LOCAL TIME ZONE '{zone}'"))
    assert verify_recent(db_session)["ok"] is True


@pytest.mark.parametrize("tamper", ["edit", "delete_last", "delete_all"])
def test_tampering_is_reported(
    db_session, runtime_stack, adapter_registry, tamper
) -> None:
    _act(db_session, runtime_stack, adapter_registry)
    run_once(db_session)
    if tamper == "edit":
        sql = """UPDATE audit_trail_entries SET payload = '{"decision":"ALLOW"}'"""
    elif tamper == "delete_last":
        sql = (
            "DELETE FROM audit_trail_entries WHERE seq ="
            " (SELECT max(seq) FROM audit_trail_entries)"
        )
    else:
        sql = "DELETE FROM audit_trail_entries"
    db_session.execute(text(sql))
    db_session.expire_all()
    assert verify_recent(db_session)["ok"] is False


def test_missing_key_still_chains_but_does_not_sign(
    db_session, runtime_stack, adapter_registry, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "audit_integrity_hmac_key", None)
    _act(db_session, runtime_stack, adapter_registry)
    assert AuditSealer(db_session).seal_pending() >= 2
    assert db_session.query(SiemExportOutbox).count() == 0
    assert db_session.query(AuditCheckpoint).count() == 0
    status = verify_recent(db_session)
    assert status["ok"] is True and status["signing_configured"] is False


def test_verify_endpoint_requires_a_signed_in_user(test_client) -> None:
    assert test_client.get("/v1/audit-integrity/verify").status_code == 401
