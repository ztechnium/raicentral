"""RAI-WP36: open, triage, assign, remediate, resolve + audit history."""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest

from rai_gateway.governance.domain import (
    GovernanceRole,
    IncidentSeverity,
    IncidentStatus,
    MembershipStatus,
)
from rai_gateway.governance.errors import (
    GovernanceConflictError,
    GovernanceNotFoundError,
)
from rai_gateway.governance.service import GovernanceService
from rai_gateway.registry.domain import AISystemStatus
from rai_gateway.registry.service import RegistryService

_ROLES = (
    GovernanceRole.BUSINESS_OWNER,
    GovernanceRole.TECHNICAL_OWNER,
    GovernanceRole.RAI_OFFICER,
    GovernanceRole.INCIDENT_MANAGER,
    GovernanceRole.BUSINESS_APPROVER,
    GovernanceRole.AUDITOR,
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
        user_id = f"wp36-{role.value.lower()}-{suffix}"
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
        system_key=f"wp36-sys-{suffix}",
        name=f"WP36 System {suffix}",
        created_by="tester",
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    gov.link_ai_system(system.id, "tester")
    return system


def test_open_triage_assign_remediate_resolve_with_history(
    gov: GovernanceService, registry: RegistryService
):
    ctx = _ctx(gov)
    system = _system(registry, gov)
    reporter = ctx["users"][GovernanceRole.BUSINESS_OWNER.value]
    manager = ctx["users"][GovernanceRole.INCIDENT_MANAGER.value]

    opened = gov.create_incident(
        system.id,
        title="Behavior deny spike",
        reported_by=reporter,
        severity=IncidentSeverity.HIGH.value,
        category="POLICY_VIOLATION",
        source="WP6_RISK_FINDING",
        description="Opened from monitoring anomaly",
    )
    assert opened["status"] == IncidentStatus.OPEN.value
    incident_id = UUID(opened["id"])

    triaged = gov.triage_incident(
        incident_id,
        actor=manager,
        reason="Confirmed anomalous deny rate",
        incident_manager=manager,
    )
    assert triaged["status"] == IncidentStatus.TRIAGED.value
    assert triaged["incident_manager"] == manager

    assigned = gov.assign_incident(
        incident_id,
        actor=manager,
        incident_manager=manager,
        reason="Confirm ownership",
    )
    assert assigned["incident_manager"] == manager

    remediating = gov.remediate_incident(
        incident_id,
        actor=manager,
        reason="Tighten tool policy",
        corrective_action="Add approval rule for send_email",
        corrective_owner=manager,
    )
    assert remediating["status"] == IncidentStatus.REMEDIATING.value

    resolved = gov.resolve_incident(
        incident_id,
        actor=manager,
        reason="Policy draft ready",
        root_cause="Unusual tool frequency without durable rule",
    )
    assert resolved["status"] == IncidentStatus.RESOLVED.value
    assert resolved["root_cause"]

    history = gov.list_incident_history(incident_id)
    assert history["schema"] == "rai.incident_history.v1"
    assert history["count"] >= 5
    actions = [
        (e.get("metadata") or {}).get("action")
        for e in history["events"]
        if isinstance(e.get("metadata"), dict)
    ]
    assert "assign" in actions
    assert (
        "triage" in actions
        or "auto_triage" in actions
        or any(
            e["to_status"] == IncidentStatus.TRIAGED.value for e in history["events"]
        )
    )
    assert "remediate" in actions
    assert "resolve" in actions
    # Ordered by time
    stamps = [e["created_at"] for e in history["events"] if e.get("created_at")]
    assert stamps == sorted(stamps)


def test_resolve_from_open_rejected(gov: GovernanceService, registry: RegistryService):
    ctx = _ctx(gov)
    system = _system(registry, gov)
    reporter = ctx["users"][GovernanceRole.BUSINESS_OWNER.value]
    manager = ctx["users"][GovernanceRole.INCIDENT_MANAGER.value]
    opened = gov.create_incident(
        system.id,
        title="Too early to resolve",
        reported_by=reporter,
        severity=IncidentSeverity.MEDIUM.value,
    )
    with pytest.raises(GovernanceConflictError, match="Cannot resolve"):
        gov.resolve_incident(
            UUID(opened["id"]),
            actor=manager,
            reason="Should fail",
        )


def test_assign_requires_manager(gov: GovernanceService, registry: RegistryService):
    ctx = _ctx(gov)
    system = _system(registry, gov)
    reporter = ctx["users"][GovernanceRole.BUSINESS_OWNER.value]
    opened = gov.create_incident(
        system.id,
        title="Needs assignee",
        reported_by=reporter,
    )
    with pytest.raises(GovernanceConflictError, match="incident_manager"):
        gov.assign_incident(
            UUID(opened["id"]),
            actor=reporter,
            incident_manager="   ",
        )


def test_invalid_triage_from_resolved(
    gov: GovernanceService, registry: RegistryService
):
    ctx = _ctx(gov)
    system = _system(registry, gov)
    reporter = ctx["users"][GovernanceRole.BUSINESS_OWNER.value]
    manager = ctx["users"][GovernanceRole.INCIDENT_MANAGER.value]
    opened = gov.create_incident(
        system.id,
        title="Lifecycle",
        reported_by=reporter,
        incident_manager=manager,
    )
    iid = UUID(opened["id"])
    gov.remediate_incident(iid, actor=manager, corrective_action="fix")
    gov.resolve_incident(iid, actor=manager, reason="done")
    with pytest.raises(GovernanceConflictError, match="Invalid incident transition"):
        gov.triage_incident(iid, actor=manager, reason="too late")


def test_history_unknown_incident(gov: GovernanceService):
    with pytest.raises(GovernanceNotFoundError):
        gov.list_incident_history(uuid.uuid4())
