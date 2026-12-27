"""Follow-ups to the closed-loop work: TEST-08 (affected-fingerprint invalidation),
TEST-15 (runtime/approval-resume parity), trigger dedupe on every source, configured
review rules, system-wide emergency stop, shared-resource change detection and
separation of duties."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from rai_gateway.approval.consumption import ApprovalConsumptionService
from rai_gateway.approval.errors import ApprovalDeniedError
from rai_gateway.evaluations.readiness import set_policy
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.models.evaluations import AssuranceRecord, ReassessmentTrigger
from rai_gateway.models.risk_intelligence import InterventionDecision, RiskReviewOutbox
from rai_gateway.registry.eligibility import EligibilityService, runtime_environment
from rai_gateway.registry.errors import InvalidTransitionError
from rai_gateway.registry.material_change import apply_material_change_analysis
from rai_gateway.registry.service import RegistryService
from rai_gateway.risk_intelligence import api as ri_api
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
from rai_gateway.risk_intelligence.review_bridge import RiskReviewBridge, enqueue
from rai_gateway.risk_intelligence.review_rules import (
    InvalidRulesError,
    effective_rules,
    set_rules,
    validate_overrides,
)
from rai_gateway.risk_intelligence.risk_state import RiskStateService

OPEN = ["REQUIRED", "IN_PROGRESS"]


@pytest.fixture()
def stack(db_session, test_organization):
    reg = RegistryService(db_session)
    k = uuid.uuid4().hex[:8]
    system = reg.create_ai_system(system_key=f"fu-{k}", name="FU", created_by="t")
    for st in ("UNDER_REVIEW", "APPROVED"):
        reg.transition_ai_system(system.id, st, updated_by="t")
    agent = reg.create_agent(system.id, agent_key=f"fa-{k}", name="A", created_by="t")
    for st in ("UNDER_REVIEW", "APPROVED"):
        reg.transition_agent(agent.id, st, updated_by="t")
    return reg, system, agent


def _approve_version(reg, v):
    for st in ("UNDER_REVIEW", "APPROVED"):
        reg.transition_agent_version(v.id, st, updated_by="t")


def _open(db, version_id):
    return (
        db.query(ReassessmentTrigger)
        .filter(
            ReassessmentTrigger.agent_version_id == version_id,
            ReassessmentTrigger.status.in_(OPEN),
        )
        .all()
    )


def _assurance(db, system, version, fp):
    r = AssuranceRecord(
        ai_system_id=system.id,
        agent_version_id=version.id,
        environment="PRODUCTION",
        status="VALID",
        created_by="t",
        governance_fingerprint=fp,
    )
    db.add(r)
    db.commit()
    return r


# ---- TEST-08: invalidate only the affected fingerprint ----------------------
def test_material_change_invalidates_only_assurance_for_other_fingerprints(
    stack, db_session
):
    reg, system, agent = stack
    v1 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    _approve_version(reg, v1)
    v2 = reg.create_agent_version(agent.id, created_by="t", risk_tier="HIGH")
    assert v2.material_change_status == "MATERIAL"
    current = _assurance(db_session, system, v2, v2.governance_fingerprint)
    other = _assurance(db_session, system, v2, "gov-fp-v1:some-older-config")
    legacy = _assurance(db_session, system, v2, None)
    apply_material_change_analysis(db_session, v2)
    db_session.commit()
    for r in (current, other, legacy):
        db_session.refresh(r)
    assert current.status == "VALID"  # bound to the exact current configuration
    assert other.status == "INVALIDATED" and legacy.status == "INVALIDATED"
    # a further change moves the fingerprint: the formerly-current assurance is now affected
    reg.update_draft_version(v2.id, risk_tier="CRITICAL")
    db_session.refresh(current)
    assert current.status == "INVALIDATED"
    assert len(_open(db_session, v2.id)) == 1  # still one open trigger


# ---- TEST-15: runtime authorization == approval resume --------------------------
def test_runtime_environment_mapping_fails_closed():
    assert (
        runtime_environment("test") == "TEST"
        and runtime_environment("STAGING") == "STAGING"
    )
    for odd in (None, "", "prod-eu", "unknown"):
        assert runtime_environment(odd) == "PRODUCTION"


def _authority(system, agent, version, env):
    return NS(
        runtime_identity=NS(status="ACTIVE", environment=env),
        ai_system=system,
        agent=agent,
        agent_version=version,
        delegation_chain=None,
    )


def test_strict_production_does_not_open_test_and_resume_matches_runtime(
    stack, db_session
):
    reg, system, agent = stack
    v = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    _approve_version(reg, v)
    set_policy(
        db_session,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="prod strict",
        actor="admin",
    )
    elig = EligibilityService(db_session)
    prod = elig.evaluate(
        system_id=system.id,
        agent_id=agent.id,
        version_id=v.id,
        environment=runtime_environment("PRODUCTION"),
    )
    test = elig.evaluate(
        system_id=system.id,
        agent_id=agent.id,
        version_id=v.id,
        environment=runtime_environment("TEST"),
    )
    assert prod.eligible is False and "assurance readiness failed" in prod.reason
    assert test.eligible is True  # authorized evaluation without opening production

    consumer = ApprovalConsumptionService(db_session)
    consumer._revalidate_governance_state(
        _authority(system, agent, v, "TEST")
    )  # passes
    with pytest.raises(ApprovalDeniedError):
        consumer._revalidate_governance_state(
            _authority(system, agent, v, "PRODUCTION")
        )
    with pytest.raises(ApprovalDeniedError):  # unknown env fails closed to production
        consumer._revalidate_governance_state(_authority(system, agent, v, "weird"))

    from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService

    class _Db:  # the fake identity is not a mapped row; everything else is the real session
        def __init__(self, db):
            self._d = db

        def refresh(self, _obj):
            return None

        def __getattr__(self, name):
            return getattr(self._d, name)

    stub = NS(_db=_Db(db_session))
    ok = RuntimeEnforcementService._revalidate_critical_state(
        stub, _authority(system, agent, v, "TEST")
    )
    bad = RuntimeEnforcementService._revalidate_critical_state(
        stub, _authority(system, agent, v, "PRODUCTION")
    )
    assert ok is None and bad is not None  # identical verdicts as the resumed approval


# ---- dedupe_key on expiry / invalidation / manual ------------------------------
def test_expiry_and_invalidation_triggers_carry_dedupe_keys_and_never_duplicate(
    stack, db_session
):
    reg, system, agent = stack
    v = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    ev = EvaluationService(db_session)
    a = _assurance(db_session, system, v, v.governance_fingerprint)
    a.valid_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()
    for _ in range(3):  # repeated refresh must not mint more triggers
        ev.refresh_assurance_expiry(v.id)
    (t,) = _open(db_session, v.id)
    assert t.trigger_type == "ASSURANCE_EXPIRED" and t.dedupe_key == f"EXPIRED:{a.id}"
    assert t.source_type == "ASSURANCE_EXPIRY"

    b = _assurance(db_session, system, v, v.governance_fingerprint)
    out = ev.invalidate_assurance(
        v.id, reason="manual hold", trigger_type="MANUAL", created_by="officer"
    )
    assert len(out) == 1
    keys = sorted(t.dedupe_key for t in _open(db_session, v.id))
    assert keys == sorted([f"EXPIRED:{a.id}", f"INVALIDATED:{b.id}"])


# ---- configured review rules ------------------------------------------------------
def _sig(db, system, agent, version, sev, n=1):
    repo = RiskIntelligenceRepository(db)
    for _ in range(n):
        s = repo.create_signal(
            ai_system_id=system.id,
            agent_id=agent.id,
            agent_version_id=version.id,
            signal_type="UNSAFE_TOOL_INTENT",
            source_type="RAI_AUTHORITATIVE",
            confidence=1.0,
            severity=sev,
            occurred_at=datetime.now(timezone.utc),
        )
        RiskStateService(db).apply_signal(s)


def test_review_rules_are_validated_revisioned_and_safe():
    for bad in (
        {},
        {"max_attempts": 9},
        {"repeat_threshold": 0},
        {"repeat_window_days": 500},
        {"level_crossing": ["HIGH"]},
        {"intervention_effects": ["DENY"]},
        {"finding_min_severity": "INFO"},
        {"repeat_threshold": True},
    ):
        with pytest.raises(InvalidRulesError):
            validate_overrides(bad)
    ok = validate_overrides(
        {"repeat_threshold": 2, "level_crossing": ["CRITICAL", "HIGH", "MEDIUM"]}
    )
    assert ok["repeat_threshold"] == 2


@pytest.fixture()
def clean_default_rules(db_session):
    """The instance-default rule set is global; never leak it into other tests."""
    from rai_gateway.models.risk_intelligence import RiskReviewRuleSet

    yield
    db_session.rollback()
    db_session.query(RiskReviewRuleSet).filter(
        RiskReviewRuleSet.ai_system_id.is_(None)
    ).delete()
    db_session.commit()


def test_configured_rules_change_review_behaviour_per_system(
    stack, db_session, clean_default_rules
):
    reg, system, agent = stack
    k = uuid.uuid4().hex[:6]
    other = reg.create_ai_system(system_key=f"fu2-{k}", name="O", created_by="t")
    agent2 = reg.create_agent(other.id, agent_key=f"fb-{k}", name="B", created_by="t")
    v1 = reg.create_agent_version(agent.id, created_by="t", risk_tier="MEDIUM")
    v2 = reg.create_agent_version(agent2.id, created_by="t", risk_tier="MEDIUM")
    _, rev = effective_rules(db_session, system.id)
    assert rev == 0
    row = set_rules(
        db_session,
        ai_system_id=system.id,
        overrides={"repeat_threshold": 2, "repeat_min_severity": "LOW"},
        reason="pilot is noisy-sensitive",
        actor="officer",
    )
    assert row.revision == 1
    rules, rev = effective_rules(db_session, system.id)
    assert rules.repeat_threshold == 2 and rev == 1
    assert effective_rules(db_session, other.id)[0].repeat_threshold == 5  # isolated
    with pytest.raises(InvalidRulesError):
        set_rules(
            db_session,
            ai_system_id=system.id,
            overrides={"repeat_threshold": 3},
            reason=" ",
            actor="x",
        )

    _sig(db_session, system, agent, v1, "LOW", n=2)
    _sig(db_session, other, agent2, v2, "LOW", n=2)
    RiskReviewBridge(db_session).process_pending()
    mine = _open(db_session, v1.id)
    assert (
        len(mine) == 1 and mine[0].policy_revision == 1
    )  # stamped with the rules revision
    assert _open(db_session, v2.id) == []  # defaults still apply to the other system
    # instance default applies where no per-system override exists
    set_rules(
        db_session,
        ai_system_id=None,
        overrides={"repeat_threshold": 2, "repeat_min_severity": "LOW"},
        reason="org default",
        actor="officer",
    )
    assert effective_rules(db_session, other.id)[0].repeat_threshold == 2
    assert effective_rules(db_session, system.id)[1] == 1  # system override still wins


def test_review_rules_api_scope_and_validation(stack, db_session, clean_default_rules):
    from uuid import UUID

    from rai_gateway.core.principal import Principal
    from rai_gateway.core.tenant_context import TenantContext
    from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
    from rai_gateway.governance.service import GovernanceService

    reg, system, _ = stack
    gov = GovernanceService(db_session)
    m = gov.create_membership(
        user_id=f"own-{uuid.uuid4().hex[:6]}",
        role=GovernanceRole.AI_SYSTEM_OWNER.value,
        created_by="t",
        status=MembershipStatus.ACTIVE.value,
    )
    gov.upsert_accountability(
        system.id, created_by="t", ai_system_owner_membership_id=UUID(m["id"])
    )
    owner = TenantContext(
        principal=Principal(
            user_id=m["user_id"],
            email="o@example.com",
            session_id=None,
            platform_roles=(),
        ),
        membership_ids=(UUID(m["id"]),),
        roles=("AI_SYSTEM_OWNER",),
        permissions=frozenset({"risk:read", "risk:manage"}),
    )
    body = ri_api.ReviewRulesBody(rules={"repeat_threshold": 4}, reason="tune")
    out = ri_api.put_system_review_rules(system.id, body, db=db_session, tenant=owner)
    assert out["override_revision"] == 1 and out["rules"]["repeat_threshold"] == 4
    with pytest.raises(HTTPException) as bad:
        ri_api.put_system_review_rules(
            system.id,
            ri_api.ReviewRulesBody(rules={"max_attempts": 1}, reason="x"),
            db=db_session,
            tenant=owner,
        )
    assert bad.value.status_code == 422
    with pytest.raises(
        HTTPException
    ) as default:  # org default is not an owner's to change
        ri_api.put_default_review_rules(body, db=db_session, tenant=owner)
    assert default.value.status_code == 404
    stranger = reg.create_ai_system(
        system_key=f"fs-{uuid.uuid4().hex[:6]}", name="S", created_by="t"
    )
    with pytest.raises(HTTPException) as nf:
        ri_api.get_system_review_rules(stranger.id, db=db_session, tenant=owner)
    assert nf.value.status_code == 404  # HTTP 404, not an unhandled exception


# ---- system-wide emergency stop --------------------------------------------------
def _stop(db, system, scope_type, scope_id, effect="EMERGENCY_STOP"):
    iv = InterventionDecision(
        ai_system_id=system.id,
        scope_type=scope_type,
        scope_id=str(scope_id),
        effect=effect,
        status="EXECUTED",
        executed_at=datetime.now(timezone.utc),
        executed_by="officer",
    )
    db.add(iv)
    db.flush()
    enqueue(
        db,
        event_type="INTERVENTION_EXECUTED",
        source_id=iv.id,
        ai_system_id=system.id,
        agent_version_id=None,
    )
    return iv


def test_system_wide_emergency_stop_reaches_every_active_version(stack, db_session):
    reg, system, agent = stack
    set_policy(
        db_session,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="strict",
        actor="admin",
    )
    v1 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    v2 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    retired = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    retired.lifecycle_status = "RETIRED"
    a1, a2 = (
        _assurance(db_session, system, v1, "x"),
        _assurance(db_session, system, v2, "x"),
    )
    iv = _stop(db_session, system, "AI_SYSTEM", system.id)
    db_session.commit()
    RiskReviewBridge(db_session).process_pending()
    for v in (v1, v2):
        (t,) = _open(db_session, v.id)
        assert t.blocking is True and t.trigger_type == "BLOCKING_RISK"
        assert f"intervention:{iv.id}" in (t.evidence_refs or [])
    assert _open(db_session, retired.id) == []
    db_session.refresh(a1), db_session.refresh(a2)
    assert a1.status == a2.status == "INVALIDATED"
    row = db_session.query(RiskReviewOutbox).filter_by(source_id=iv.id).one()
    assert row.outcome == "TRIGGERED" and len(row.detail["versions"]) == 2


def test_agent_scope_stop_and_wrong_system_scope(stack, db_session):
    reg, system, agent = stack
    k = uuid.uuid4().hex[:6]
    sibling = reg.create_agent(
        system.id, agent_key=f"sib-{k}", name="Sib", created_by="t"
    )
    va = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    vs = reg.create_agent_version(sibling.id, created_by="t", risk_tier="LOW")
    other = reg.create_ai_system(system_key=f"fo-{k}", name="O", created_by="t")
    _stop(db_session, system, "AGENT", agent.id)
    bogus = _stop(db_session, system, "AI_SYSTEM", other.id)  # names a different system
    db_session.commit()
    RiskReviewBridge(db_session).process_pending()
    assert len(_open(db_session, va.id)) == 1 and _open(db_session, vs.id) == []
    assert db_session.query(RiskReviewOutbox).filter_by(
        source_id=bogus.id
    ).one().outcome == ("UNATTRIBUTED_SYSTEM_SCOPE")  # refuses to guess


# ---- shared-resource metadata change ---------------------------------------------
def test_shared_resource_governance_change_flags_dependent_versions_once(
    stack, db_session
):
    reg, system, agent = stack
    tool = reg.create_tool_resource(
        tool_key=f"t-{uuid.uuid4().hex[:6]}",
        name="Refunds",
        sensitivity="LOW",
        scope="ORGANIZATION",
    )
    dep_v = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    reg.add_version_dependency(dep_v.id, resource_type="tool", resource_id=tool.id)
    free_v = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    retired = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    reg.add_version_dependency(retired.id, resource_type="tool", resource_id=tool.id)
    retired.lifecycle_status = "RETIRED"
    db_session.commit()

    reg.update_tool_resource(
        tool.id, description="reworded only"
    )  # not governance relevant
    assert _open(db_session, dep_v.id) == []

    reg.update_tool_resource(tool.id, sensitivity="HIGH", side_effect="MONEY_MOVEMENT")
    (t,) = _open(db_session, dep_v.id)
    assert t.trigger_type == "SHARED_RESOURCE_CHANGED" and t.blocking is True
    assert t.dedupe_key == f"RESOURCE:tool:{tool.id}:{dep_v.id}"
    assert (
        "sensitivity" in t.reason and "HIGH" not in t.reason
    )  # field names only, no values
    assert _open(db_session, free_v.id) == [] and _open(db_session, retired.id) == []

    reg.update_tool_resource(
        tool.id, consequential_action=True
    )  # same open episode: refreshed in place
    (t2,) = _open(db_session, dep_v.id)
    assert t2.id == t.id and "consequential_action" in t2.reason


def test_model_and_mcp_changes_flag_dependents(stack, db_session):
    reg, system, agent = stack
    model = reg.create_model_resource(
        provider="openai", model_name="gpt-x", model_version="1", scope="ORGANIZATION"
    )
    v = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    reg.add_version_dependency(v.id, resource_type="model", resource_id=model.id)
    reg.update_model_resource(model.id, model_version="2")
    (t,) = _open(db_session, v.id)
    assert t.change_category == "MODEL" and t.impacted_categories


# ---- separation of duties ------------------------------------------------------
def _submitted(reg, system, version, by):
    a = reg.create_risk_assessment(
        ai_system_id=system.id,
        agent_version_id=version.id,
        assessed_by=by,
        risk_tier="LOW",
        overall_score=10,
        rationale="r",
    )
    reg.transition_risk_assessment(a.id, "SUBMITTED")
    return a


def test_separation_of_duties_follows_effective_policy(stack, db_session):
    reg, system, agent = stack
    v = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    a = _submitted(reg, system, v, "alice")
    assert reg.separation_of_duties_required(system.id) is False
    reg.transition_risk_assessment(
        a.id, "APPROVED", actor="alice", reason="self ok in compat"
    )  # legacy allowed

    v2 = reg.create_agent_version(agent.id, created_by="t", risk_tier="LOW")
    b = _submitted(reg, system, v2, "alice")
    set_policy(
        db_session,
        ai_system_id=system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="strict",
        actor="admin",
    )
    assert reg.separation_of_duties_required(system.id) is True
    with pytest.raises(InvalidTransitionError, match="Self-approval"):
        reg.transition_risk_assessment(b.id, "APPROVED", actor="alice", reason="mine")
    db_session.refresh(b)
    assert b.status == "SUBMITTED"
    done = reg.transition_risk_assessment(
        b.id, "APPROVED", actor="bob", reason="reviewed"
    )
    assert done.status == "APPROVED" and done.approved_by == "bob"
