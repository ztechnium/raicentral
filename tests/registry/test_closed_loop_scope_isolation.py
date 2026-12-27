"""TEST-24: ownership / scope isolation for the closed-loop version governance surface.

Owner-scoped callers (AI_SYSTEM_OWNER / BUSINESS_OWNER) must never read or change
another AI system's assessments, material changes, readiness, assurance, risk
governance or readiness policy. Out-of-scope resources look *not found*, never
forbidden, so existence is not disclosed. Data written for one system must not
influence another system's current assessment, readiness policy or risk summary.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from uuid import UUID

import pytest
from fastapi import HTTPException

from rai_gateway.core.principal import Principal
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.evaluations import api as eval_api
from rai_gateway.evaluations.readiness import (
    ReadinessMode,
    effective_policy,
    set_policy,
)
from rai_gateway.evaluations.service import EvaluationService
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.governance.service import GovernanceService
from rai_gateway.models.evaluations import ReassessmentTrigger
from rai_gateway.registry import api as reg_api
from rai_gateway.registry.assessment import AssessmentValidity
from rai_gateway.registry.errors import RegistryError, RelationshipError
from rai_gateway.registry.service import RegistryService
from rai_gateway.risk_intelligence import api as ri_api
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
from rai_gateway.risk_intelligence.review_bridge import RiskReviewBridge
from rai_gateway.risk_intelligence.risk_state import RiskStateService

PERMS = frozenset(
    {
        "registry:read",
        "registry:write",
        "risk:read",
        "evaluation:read",
        "evaluation:manage",
        "assurance:read",
        "deployment_gate:read",
        "deployment_gate:manage",
    }
)


def _tenant(member: dict, roles: tuple[str, ...], platform: tuple[str, ...] = ()):
    return TenantContext(
        principal=Principal(
            user_id=member["user_id"],
            email=f"{member['user_id']}@example.com",
            session_id=None,
            platform_roles=platform,
        ),
        membership_ids=(UUID(member["id"]),),
        roles=roles,
        permissions=PERMS,
    )


def _member(gov, role):
    return gov.create_membership(
        user_id=f"u-{role.value.lower()}-{uuid.uuid4().hex[:6]}",
        role=role.value,
        created_by="tester",
        status=MembershipStatus.ACTIVE.value,
    )


def _approve(reg, system_id, version_id, tier="LOW", score=20):
    a = reg.create_risk_assessment(
        ai_system_id=system_id,
        agent_version_id=version_id,
        assessed_by="assessor",
        risk_tier=tier,
        overall_score=score,
        rationale="synthetic",
    )
    reg.transition_risk_assessment(a.id, "SUBMITTED")
    reg.transition_risk_assessment(a.id, "APPROVED", actor="approver", reason="ok")
    return a


@pytest.fixture()
def world(db_session, test_organization):
    reg, gov = RegistryService(db_session), GovernanceService(db_session)
    sides = {}
    for name in ("a", "b"):
        key = uuid.uuid4().hex[:8]
        system = reg.create_ai_system(
            system_key=f"iso-{name}-{key}", name=f"Iso {name}", created_by="t"
        )
        agent = reg.create_agent(
            system.id, agent_key=f"ag-{name}-{key}", name="A", created_by="t"
        )
        v = reg.create_agent_version(agent.id, created_by="t", risk_tier="MEDIUM")
        owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
        biz = _member(gov, GovernanceRole.BUSINESS_OWNER)
        gov.upsert_accountability(
            system.id,
            created_by="t",
            ai_system_owner_membership_id=UUID(owner["id"]),
            business_owner_membership_id=UUID(biz["id"]),
        )
        sides[name] = NS(
            system=system,
            agent=agent,
            version=v,
            owner=_tenant(owner, ("AI_SYSTEM_OWNER",)),
            biz=_tenant(biz, ("BUSINESS_OWNER",)),
        )
    admin = _member(gov, GovernanceRole.ORGANIZATION_ADMIN)
    return NS(
        reg=reg,
        db=db_session,
        a=sides["a"],
        b=sides["b"],
        admin=_tenant(admin, ("ORGANIZATION_ADMIN",)),
        ev=EvaluationService(db_session),
    )


def _is_404(fn, *a, **kw):
    with pytest.raises((HTTPException, RegistryError)) as e:
        fn(*a, **kw)
    return getattr(e.value, "status_code", None) == 404


def _calls(w, victim, caller_tenant):
    """Every closed-loop endpoint, aimed at ``victim``'s resources."""
    reg, ev, db = w.reg, w.ev, w.db
    vid, sid = victim.version.id, victim.system.id
    a = _approve(reg, sid, vid)
    pending = reg.create_risk_assessment(
        ai_system_id=sid,
        agent_version_id=vid,
        assessed_by="x",
        risk_tier="LOW",
        overall_score=10,
        rationale="draft",
    )
    t = caller_tenant
    return {
        "assessment.create": lambda: reg_api.create_assessment(
            reg_api.RiskAssessmentCreate(
                ai_system_id=sid, agent_version_id=vid, risk_tier="LOW", overall_score=5
            ),
            svc=reg,
            tenant=t,
        ),
        "assessment.get": lambda: reg_api.get_assessment(a.id, svc=reg, tenant=t),
        "assessment.lifecycle": lambda: reg_api.transition_assessment(
            pending.id,
            reg_api.AssessmentTransition(status="SUBMITTED"),
            svc=reg,
            tenant=t,
        ),
        "assessment.finding": lambda: reg_api.create_finding(
            a.id,
            reg_api.RiskFindingCreate(category="X", severity="LOW", title="t"),
            svc=reg,
            tenant=t,
        ),
        "assessment.current": lambda: reg_api.get_current_version_assessment(
            vid, svc=reg, tenant=t
        ),
        "assessment.start_reassessment": lambda: reg_api.start_reassessment(
            vid, reg_api.StartReassessmentBody(trigger_ids=[]), svc=reg, tenant=t
        ),
        "assessment.list": lambda: reg_api.list_version_assessments(
            vid, svc=reg, tenant=t
        ),
        "material_changes": lambda: reg_api.get_material_changes(
            vid, include_history=True, svc=reg, tenant=t
        ),
        "risk_governance": lambda: ri_api.version_risk_governance(vid, db=db, tenant=t),
        "readiness": lambda: eval_api.deployment_readiness(vid, tenant=t, svc=ev),
        "assurance": lambda: eval_api.get_assurance(vid, tenant=t, svc=ev),
        "triggers": lambda: eval_api.list_reassessment_triggers(vid, tenant=t, svc=ev),
        "gate.evidence": lambda: eval_api.get_gate_evidence(vid, tenant=t, svc=ev),
        "gate.evaluations": lambda: eval_api.list_gate_evaluations(
            vid, tenant=t, svc=ev
        ),
        "gate.evaluate": lambda: eval_api.evaluate_gate(
            vid, eval_api.GateEvaluateRequest(), tenant=t, svc=ev
        ),
        "gate.reevaluate": lambda: eval_api.reevaluate_gate(
            vid, eval_api.GateReevaluateRequest(), tenant=t, svc=ev
        ),
        "policy.get": lambda: eval_api.get_readiness_policy(sid, tenant=t, svc=ev),
        "policy.put": lambda: eval_api.set_readiness_policy(
            sid,
            eval_api.ReadinessPolicyBody(mode="STRICT", reason="x"),
            tenant=t,
            svc=ev,
        ),
    }


def _names(w):
    return list(_calls(w, w.b, w.a.owner))


@pytest.mark.parametrize("who", ["owner", "biz"])
def test_scoped_caller_gets_404_for_every_endpoint_of_another_system(world, who):
    w = world
    caller = getattr(w.a, who)
    calls = _calls(w, w.b, caller)
    leaked = [n for n, fn in calls.items() if not _is_404(fn)]
    assert leaked == [], f"cross-system access not blocked: {leaked}"


def test_cross_system_attempts_leave_no_side_effects(world):
    w = world
    calls = _calls(w, w.b, w.a.owner)
    for fn in calls.values():
        try:
            fn()
        except (HTTPException, RegistryError):
            pass
    # no policy revision, no new assessment, no trigger reached system B
    assert effective_policy(w.db, w.b.system.id, "PRODUCTION") == (
        ReadinessMode.COMPATIBILITY,
        0,
    )
    rows = w.reg.list_assessments_for_version(w.b.version.id)
    assert {r.status for r in rows} <= {"DRAFT", "APPROVED"} and len(rows) == 2
    assert (
        w.db.query(ReassessmentTrigger)
        .filter_by(agent_version_id=w.b.version.id)
        .count()
        == 0
    )


@pytest.mark.parametrize("who", ["owner", "biz"])
def test_scoped_caller_keeps_full_access_to_own_system(world, who):
    w = world
    calls = _calls(w, w.a, getattr(w.a, who))
    # GETs must work for the owner of the system
    for name in (
        "assessment.current",
        "assessment.list",
        "material_changes",
        "risk_governance",
        "readiness",
        "assurance",
        "triggers",
        "policy.get",
    ):
        calls[name]()


def test_unscoped_roles_and_platform_admin_are_not_restricted(world):
    w = world
    for caller in (w.admin,):
        calls = _calls(w, w.b, caller)
        for name in (
            "assessment.current",
            "material_changes",
            "risk_governance",
            "readiness",
            "assurance",
            "policy.get",
        ):
            calls[name]()


def test_owner_of_nothing_sees_nothing(world):
    w = world
    gov = GovernanceService(w.db)
    lone = _tenant(_member(gov, GovernanceRole.AI_SYSTEM_OWNER), ("AI_SYSTEM_OWNER",))
    calls = _calls(w, w.a, lone)
    assert [n for n, fn in calls.items() if not _is_404(fn)] == []


def test_non_widening_roles_do_not_unlock_other_systems(world):
    w = world
    owner = w.a.owner
    widened = TenantContext(
        principal=owner.principal,
        membership_ids=owner.membership_ids,
        roles=("AI_SYSTEM_OWNER", "COMPLIANCE_OFFICER"),
        permissions=PERMS,
    )
    calls = _calls(w, w.b, widened)
    assert [n for n, fn in calls.items() if not _is_404(fn)] == []


def test_unknown_and_out_of_scope_versions_are_indistinguishable(world):
    w = world
    _approve(w.reg, w.b.system.id, w.b.version.id)
    for fn, args in (
        (reg_api.get_current_version_assessment, ()),
        (reg_api.get_material_changes, ()),
    ):
        with pytest.raises(HTTPException) as hidden:
            fn(w.b.version.id, *args, svc=w.reg, tenant=w.a.owner)
        with pytest.raises(HTTPException) as missing:
            fn(uuid.uuid4(), *args, svc=w.reg, tenant=w.a.owner)
        assert hidden.value.status_code == missing.value.status_code == 404


# ---- data-layer isolation (no API caller involved) ---------------------------
def test_assessment_of_one_system_is_never_current_for_another(world):
    w = world
    _approve(w.reg, w.a.system.id, w.a.version.id)
    cur_b = w.reg.resolve_current_assessment(w.b.system.id, w.b.version.id)
    assert cur_b.assessment is None
    # an assessment cannot be created across systems/versions
    with pytest.raises(RelationshipError):
        w.reg.create_risk_assessment(
            ai_system_id=w.a.system.id,
            agent_version_id=w.b.version.id,
            assessed_by="x",
            risk_tier="LOW",
            overall_score=1,
            rationale="x",
        )
    # nor does a system-level A assessment count as B's version assessment
    from rai_gateway.registry.assessment import derive_validity

    a_row = w.reg.list_assessments_for_version(w.a.version.id)[0]
    assert (
        derive_validity(
            a_row,
            ai_system_id=w.b.system.id,
            agent_version_id=w.b.version.id,
            now=datetime.now(timezone.utc),
        )
        == AssessmentValidity.WRONG_SCOPE
    )


def test_readiness_policy_is_per_system(world):
    w = world
    set_policy(
        w.db,
        ai_system_id=w.a.system.id,
        environment="PRODUCTION",
        mode="STRICT",
        reason="a only",
        actor="admin",
    )
    assert (
        effective_policy(w.db, w.a.system.id, "PRODUCTION")[0] == ReadinessMode.STRICT
    )
    assert effective_policy(w.db, w.b.system.id, "PRODUCTION") == (
        ReadinessMode.COMPATIBILITY,
        0,
    )
    # strictness of A does not make B ineligible, and A without assessment is denied
    assert (
        w.ev.evaluate_readiness(
            w.a.version.id, "PRODUCTION", include_lifecycle=False
        ).eligible
        is False
    )
    set_policy(
        w.db,
        ai_system_id=w.b.system.id,
        environment="PRODUCTION",
        mode="COMPATIBILITY",
        reason="b",
        actor="admin",
    )
    assert (
        effective_policy(w.db, w.a.system.id, "PRODUCTION")[0] == ReadinessMode.STRICT
    )


def test_runtime_risk_and_triggers_stay_inside_their_version_and_system(world):
    w = world
    repo = RiskIntelligenceRepository(w.db)
    s = repo.create_signal(
        ai_system_id=w.a.system.id,
        agent_id=w.a.agent.id,
        agent_version_id=w.a.version.id,
        signal_type="UNSAFE_TOOL_INTENT",
        source_type="RAI_AUTHORITATIVE",
        confidence=1.0,
        severity="CRITICAL",
        occurred_at=datetime.now(timezone.utc),
    )
    RiskStateService(w.db).apply_signal(s)
    RiskReviewBridge(w.db).process_pending()

    def opened(v):
        return (
            w.db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == v.id,
                ReassessmentTrigger.status.in_(["REQUIRED", "IN_PROGRESS"]),
            )
            .count()
        )

    assert opened(w.a.version) == 1 and opened(w.b.version) == 0
    summ_b = ri_api.version_risk_governance(w.b.version.id, db=w.db, tenant=w.admin)
    assert summ_b["observed_cumulative"].get("signal_count", 0) == 0
    ready_b = w.ev.evaluate_readiness(
        w.b.version.id, "PRODUCTION", include_lifecycle=False
    )
    assert not any(c.reason_code == "REASSESSMENT_OPEN" for c in ready_b.checks)


def test_baseline_never_resolves_to_another_systems_version(world):
    w = world
    from rai_gateway.registry.material_change import resolve_baseline

    reg = w.reg
    # system A has an approved, frozen version; B's first version must not pick it up
    for st in ("UNDER_REVIEW", "APPROVED"):
        reg.transition_agent_version(w.a.version.id, st, updated_by="t")
    b = resolve_baseline(w.db, reg.get_agent_version(w.b.version.id))
    assert b.version_id in (None,) and b.state in ("FIRST_VERSION", "BASELINE_MISSING")
