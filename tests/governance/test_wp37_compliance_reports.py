"""RAI-WP37: framework registry, NIST/ISO/EU mappings, export, review/exception."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from rai_gateway.governance.compliance import (
    EU_AI_ACT,
    ISO_42001,
    NIST_AI_RMF,
    build_compliance_report,
    ensure_compliance_framework_registry,
    export_compliance_report,
    list_framework_mappings,
    list_framework_registry,
)
from rai_gateway.governance.domain import (
    ControlAssessmentStatus,
    ExceptionStatus,
    GovernanceRole,
    MembershipStatus,
    ReviewDecision,
    ReviewStatus,
    ReviewType,
)
from rai_gateway.governance.errors import (
    GovernanceDeniedError,
    GovernanceNotFoundError,
    SeparationOfDutiesError,
)
from rai_gateway.governance.service import GovernanceService
from rai_gateway.models.governance import ControlRequirement
from rai_gateway.registry.domain import AISystemStatus
from rai_gateway.registry.service import RegistryService

_ROLES = (
    GovernanceRole.BUSINESS_OWNER,
    GovernanceRole.TECHNICAL_OWNER,
    GovernanceRole.RAI_OFFICER,
    GovernanceRole.AUDITOR,
    GovernanceRole.BUSINESS_APPROVER,
)


@pytest.fixture()
def gov(db_session) -> GovernanceService:
    return GovernanceService(db_session)


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


def _ctx(gov: GovernanceService) -> dict:
    suffix = uuid.uuid4().hex[:8]
    users = {}
    for role in _ROLES:
        user_id = f"wp37-{role.value.lower()}-{suffix}"
        gov.create_membership(
            user_id=user_id,
            role=role.value,
            created_by="tester",
            status=MembershipStatus.ACTIVE.value,
        )
        users[role.value] = user_id
    return {"users": users, "suffix": suffix}


def _system(registry: RegistryService, gov: GovernanceService):
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp37-sys-{suffix}",
        name=f"WP37 System {suffix}",
        created_by="tester",
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    gov.link_ai_system(system.id, "tester")
    return system


def test_framework_registry_includes_pilot_nist_iso_eu(db_session):
    ensure_compliance_framework_registry(db_session, created_by="tester")
    items = list_framework_registry(db_session)
    keys = {i["framework_key"] for i in items}
    assert "rai-pilot-v1" in keys
    assert NIST_AI_RMF in keys
    assert ISO_42001 in keys
    assert EU_AI_ACT in keys
    assert all(i["certification_claim"] is False for i in items)
    nist = next(i for i in items if i["framework_key"] == NIST_AI_RMF)
    assert nist["mapping_count"] > 0


def test_mappings_per_framework_and_unknown_negative(db_session):
    ensure_compliance_framework_registry(db_session, created_by="tester")
    for framework in (NIST_AI_RMF, ISO_42001, EU_AI_ACT):
        rows = list_framework_mappings(db_session, external_framework=framework)
        assert rows, f"expected mappings for {framework}"
        assert all(r["external_framework"] == framework for r in rows)
        assert all(r["certification_claim"] is False for r in rows)

    with pytest.raises(GovernanceNotFoundError):
        list_framework_mappings(db_session, external_framework="NOT-A-REAL-FRAMEWORK")


def test_compliance_report_effectiveness_and_export(
    gov: GovernanceService, registry: RegistryService, db_session
):
    ctx = _ctx(gov)
    system = _system(registry, gov)
    ensure_compliance_framework_registry(db_session, created_by="tester")

    requirement = db_session.query(ControlRequirement).first()
    assert requirement is not None
    gov.record_manual_assessment(
        system.id,
        control_requirement_id=requirement.id,
        status=ControlAssessmentStatus.SATISFIED.value,
        assessed_by=ctx["users"][GovernanceRole.RAI_OFFICER.value],
        notes="WP37 effectiveness sample",
    )

    report = build_compliance_report(db_session, ai_system_id=system.id)
    assert report["certification_claim"] is False
    assert report["control_effectiveness"]["assessments_total"] >= 1
    assert report["control_effectiveness"]["effective_pass"] >= 1
    assert report["mappings_total"] > 0
    assert "report_digest" in report

    export = export_compliance_report(
        db_session,
        ai_system_id=system.id,
        include_mappings=True,
        generated_by="tester",
    )
    assert export["export_format"] == "rai.compliance_export.v1"
    assert export["certification_claim"] is False
    assert export["export_digest"]
    assert len(export["mappings"]) == report["mappings_total"]


def test_review_and_exception_lifecycle_with_negatives(
    gov: GovernanceService, registry: RegistryService, db_session
):
    ctx = _ctx(gov)
    system = _system(registry, gov)
    requester = ctx["users"][GovernanceRole.BUSINESS_OWNER.value]
    officer = ctx["users"][GovernanceRole.RAI_OFFICER.value]

    review = gov.create_review(
        system.id,
        review_type=ReviewType.PRE_PRODUCTION.value,
        requested_by=requester,
    )
    review_id = UUID(review["id"])
    decided = gov.decide_review(
        review_id,
        decision=ReviewDecision.APPROVE.value,
        decided_by=officer,
        decision_reason="Controls adequate for pilot",
    )
    assert decided["decision"] == ReviewDecision.APPROVE.value
    assert decided["status"] == ReviewStatus.COMPLETED.value

    # Non-waivable control cannot be excepted
    non_waivable = (
        db_session.query(ControlRequirement)
        .filter(ControlRequirement.non_waivable.is_(True))
        .first()
    )
    assert non_waivable is not None
    with pytest.raises(GovernanceDeniedError):
        gov.request_exception(
            system.id,
            business_justification="Try to waive identity binding",
            requester=requester,
            control_requirement_id=non_waivable.id,
        )

    waivable = (
        db_session.query(ControlRequirement)
        .filter(ControlRequirement.non_waivable.is_(False))
        .first()
    )
    assert waivable is not None
    exc = gov.request_exception(
        system.id,
        business_justification="Temporary monitoring gap with compensating log review",
        requester=requester,
        control_requirement_id=waivable.id,
        valid_until=datetime.now(timezone.utc) + timedelta(days=30),
    )
    assert exc["status"] == ExceptionStatus.REQUESTED.value
    exc_id = UUID(exc["id"])

    with pytest.raises(SeparationOfDutiesError):
        gov.approve_exception(
            exc_id, approver=requester, decision_reason="self approve"
        )

    approved = gov.approve_exception(
        exc_id, approver=officer, decision_reason="Compensating controls accepted"
    )
    assert approved["status"] == ExceptionStatus.APPROVED.value

    revoked = gov.revoke_exception(exc_id, actor=officer, decision_reason="Gap closed")
    assert revoked["status"] == ExceptionStatus.REVOKED.value
