"""WP1: current-approved assessment resolver, approval validation, supersede."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.registry.assessment import (
    AssessmentValidity,
    resolve_current,
    tier_for_score,
)
from rai_gateway.registry.errors import InvalidTransitionError
from rai_gateway.registry.service import RegistryService


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


@pytest.fixture()
def scope(registry, test_organization):
    system = registry.create_ai_system(
        system_key=f"as-{uuid.uuid4().hex[:8]}", name="S", created_by="t"
    )
    agent = registry.create_agent(
        system.id,
        agent_key=f"a-{uuid.uuid4().hex[:6]}",
        name="A",
        created_by="t",
    )
    version = registry.create_agent_version(agent.id, created_by="t")
    return system, version


def _draft(registry, system, version, score=40, tier="MEDIUM", **kw):
    return registry.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=version.id if version else None,
        assessed_by="assessor",
        risk_tier=tier,
        overall_score=score,
        rationale=kw.pop("rationale", "because"),
        **kw,
    )


def _approve(registry, a, actor="approver", **kw):
    registry.transition_risk_assessment(a.id, "SUBMITTED")
    return registry.transition_risk_assessment(a.id, "APPROVED", actor=actor, **kw)


def test_tier_bands_inclusive():
    assert [tier_for_score(s) for s in (0, 24, 25, 49, 50, 74, 75, 100)] == [
        "LOW",
        "LOW",
        "MEDIUM",
        "MEDIUM",
        "HIGH",
        "HIGH",
        "CRITICAL",
        "CRITICAL",
    ]


def test_draft_and_submitted_are_not_current(registry, scope):
    system, version = scope
    a = _draft(registry, system, version)
    assert registry.resolve_current_assessment(system.id, version.id).assessment is None
    registry.transition_risk_assessment(a.id, "SUBMITTED")
    cur = registry.resolve_current_assessment(system.id, version.id)
    assert cur.assessment is None and cur.validity is AssessmentValidity.NOT_APPROVED


def test_approved_is_current_and_new_draft_does_not_revoke(registry, scope):
    system, version = scope
    a1 = _approve(registry, _draft(registry, system, version))
    assert a1.approved_by == "approver" and a1.next_review_at is not None
    _draft(registry, system, version, score=60, tier="HIGH")
    cur = registry.resolve_current_assessment(system.id, version.id)
    assert cur.assessment.id == a1.id


def test_approve_new_supersedes_old_atomically_with_unique_revisions(registry, scope):
    system, version = scope
    a1 = _approve(registry, _draft(registry, system, version))
    a2 = _approve(registry, _draft(registry, system, version, score=60, tier="HIGH"))
    registry._db.refresh(a1)
    assert a1.status == "SUPERSEDED" and a1.superseded_by_id == a2.id
    assert a1.superseded_at is not None
    assert (a1.assessment_version, a2.assessment_version) == (1, 2)
    assert (
        registry.resolve_current_assessment(system.id, version.id).assessment.id
        == a2.id
    )


def test_approval_validation_rejects(registry, scope):
    system, version = scope
    bad_tier = _draft(registry, system, version, score=80, tier="LOW")
    registry.transition_risk_assessment(bad_tier.id, "SUBMITTED")
    with pytest.raises(InvalidTransitionError, match="inconsistent"):
        registry.transition_risk_assessment(bad_tier.id, "APPROVED", actor="x")

    no_rat = _draft(registry, system, version, rationale="  ")
    registry.transition_risk_assessment(no_rat.id, "SUBMITTED")
    with pytest.raises(InvalidTransitionError, match="Rationale"):
        registry.transition_risk_assessment(no_rat.id, "APPROVED", actor="x")

    past = _draft(
        registry,
        system,
        version,
        next_review_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
    )
    registry.transition_risk_assessment(past.id, "SUBMITTED")
    with pytest.raises(InvalidTransitionError, match="future"):
        registry.transition_risk_assessment(past.id, "APPROVED", actor="x")

    selfa = _draft(registry, system, version)
    registry.transition_risk_assessment(selfa.id, "SUBMITTED")
    with pytest.raises(InvalidTransitionError, match="Self-approval"):
        registry.transition_risk_assessment(
            selfa.id, "APPROVED", actor="assessor", enforce_separation_of_duties=True
        )


def test_stale_revision_rejected(registry, scope):
    system, version = scope
    a = _draft(registry, system, version)
    registry.transition_risk_assessment(a.id, "SUBMITTED")
    with pytest.raises(InvalidTransitionError, match="expected"):
        registry.transition_risk_assessment(
            a.id, "APPROVED", actor="x", expected_revision=99
        )


def test_expiry_fingerprint_and_scope(registry, scope):
    system, version = scope
    a = _approve(registry, _draft(registry, system, version))
    now = datetime.now(timezone.utc)
    kw = dict(ai_system_id=system.id, agent_version_id=version.id)
    later = now + timedelta(days=365)
    assert resolve_current([a], now=later, **kw).validity is AssessmentValidity.EXPIRED
    a.configuration_fingerprint = "aaa"
    assert (
        resolve_current([a], now=now, current_fingerprint="bbb", **kw).validity
        is AssessmentValidity.STALE
    )
    # system-only record cannot satisfy exact-version requirement
    sys_only = _approve(registry, _draft(registry, system, None))
    assert (
        registry.resolve_current_assessment(system.id, version.id).assessment.id == a.id
    )
    assert resolve_current([sys_only], now=now, **kw).assessment is None


def test_legacy_approved_without_provenance_is_unverified(registry, scope):
    system, version = scope
    a = _draft(registry, system, version)
    a.status = "APPROVED"  # legacy row: no approved_at / next_review_at
    registry._db.commit()
    cur = registry.resolve_current_assessment(system.id, version.id)
    assert cur.assessment is None
    assert cur.validity is AssessmentValidity.LEGACY_UNVERIFIED
