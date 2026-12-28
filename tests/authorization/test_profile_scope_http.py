"""HTTP-level proof that profile-bound roles are deny-by-default and scoped.

Callers go through the real membership resolution, RBAC seed, profile guard and
handlers. Only token decoding is replaced (the principal is injected), and the
guard is invoked exactly where ``require_user`` invokes it.
"""

from __future__ import annotations

import re
import uuid
from uuid import UUID

import pytest
from fastapi import Depends, Request

from rai_gateway.core.authorization import (
    _apply_profile_guard,
    _limit_to_tenant,
    _store_principal,
    require_user,
)
from rai_gateway.core.database import get_db
from rai_gateway.core.principal import Principal
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.governance.service import GovernanceService
from rai_gateway.main import app
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.registry.service import RegistryService
from rai_gateway.services.admin_console import _ensure_default_rbac_seed

R = GovernanceRole


@pytest.fixture(autouse=True)
def _remove_rows_this_test_created(db_session):
    """The test schema is shared by the whole session: leave no aggregates behind.

    Other suites assert org-wide totals (spend, incidents, controls), so every
    row these tests add to those tables is removed afterwards.
    """
    from rai_gateway.models.evaluations import AssuranceRecord
    from rai_gateway.models.governance import (
        AIIncident,
        ControlAssessment,
        ControlFramework,
        ControlMapping,
        ControlObjective,
        ControlRequirement,
        GovernanceException,
        GovernanceReview,
        IncidentCorrectiveAction,
        IncidentTransition,
    )
    from rai_gateway.models.metering import RuntimeMeteringSpan
    from rai_gateway.models.network_bypass import ObservedConnectionEvent

    # Children first.
    order = [
        ObservedConnectionEvent,
        AssuranceRecord,
        RuntimeMeteringSpan,
        IncidentCorrectiveAction,
        IncidentTransition,
        AIIncident,
        ControlAssessment,
        GovernanceException,
        GovernanceReview,
        ControlMapping,
        ControlRequirement,
        ControlObjective,
        ControlFramework,
    ]
    before = {m: {r[0] for r in db_session.query(m.id).all()} for m in order}
    yield
    db_session.rollback()
    for model in order:
        for row in (
            db_session.query(model)
            .filter(model.id.notin_(before[model]) if before[model] else True)
            .all()
        ):
            db_session.delete(row)
        db_session.commit()


@pytest.fixture()
def gov(db_session):
    return GovernanceService(db_session)


@pytest.fixture()
def registry(db_session):
    return RegistryService(db_session)


@pytest.fixture()
def http(db_session, test_client, monkeypatch):
    import rai_gateway.core.authorization as authorization

    monkeypatch.setattr(
        authorization, "is_email_verified_for_mutation", lambda *_: True
    )
    _ensure_default_rbac_seed(db_session)
    current: dict[str, Principal] = {}

    def _override(request: Request, db=Depends(get_db)) -> Principal:
        principal = current["p"]
        _store_principal(request, principal)
        _limit_to_tenant(request, db, principal)
        _apply_profile_guard(request, db, principal)
        return principal

    app.dependency_overrides[require_user] = _override

    def as_user(user_id: str, **kw):
        current["p"] = Principal(
            user_id=user_id,
            email=f"{user_id}@example.com",
            session_id=None,
            platform_roles=kw.get("platform", ()),
        )
        return test_client

    try:
        yield as_user
    finally:
        app.dependency_overrides.pop(require_user, None)


def _member(gov, role: R, user_id: str | None = None) -> dict:
    return gov.create_membership(
        user_id=user_id or f"u-{role.value.lower()}-{uuid.uuid4().hex[:6]}",
        role=role.value,
        created_by="t",
        status=MembershipStatus.ACTIVE.value,
    )


def _system(registry):
    k = uuid.uuid4().hex[:8]
    return registry.create_ai_system(system_key=f"s-{k}", name=f"S {k}", created_by="t")


@pytest.fixture()
def world(db_session, gov, registry):
    a1, a2, a3 = _system(registry), _system(registry), _system(registry)
    bo1 = _member(gov, R.BUSINESS_OWNER)
    bo2 = _member(gov, R.BUSINESS_OWNER)
    bo0 = _member(gov, R.BUSINESS_OWNER)
    aso = _member(gov, R.AI_SYSTEM_OWNER)
    admin = _member(gov, R.ORGANIZATION_ADMIN)
    fin = _member(gov, R.FINANCIAL_OFFICER)
    sec = _member(gov, R.INFORMATION_SECURITY_OFFICER)
    comp = _member(gov, R.COMPLIANCE_OFFICER)
    gov.upsert_accountability(
        a1.id,
        created_by="t",
        business_owner_membership_id=UUID(bo1["id"]),
        ai_system_owner_membership_id=UUID(aso["id"]),
    )
    gov.upsert_accountability(
        a2.id, created_by="t", business_owner_membership_id=UUID(bo2["id"])
    )
    w = dict(
        a1=a1,
        a2=a2,
        a3=a3,
        bo1=bo1,
        bo2=bo2,
        bo0=bo0,
        aso=aso,
        admin=admin,
        fin=fin,
        sec=sec,
        comp=comp,
    )
    # Seed one incident, review and exception per system through the admin.
    for key in ("a1", "a2", "a3"):
        gov.create_incident(w[key].id, reported_by="t", title=f"inc-{key}")
        gov.create_review(w[key].id, requested_by="t", review_type="PERIODIC")
        gov.request_exception(
            w[key].id, requester="t", business_justification=f"exc-{key}"
        )
    return w


def _ids(resp, key="items"):
    body = resp.json()
    return body[key] if isinstance(body, dict) else body


# --- Business Owner: same-tenant unauthorized systems -------------------------


def test_business_owner_registry_scope(http, world):
    c = http(world["bo1"]["user_id"])
    ids = {s["id"] for s in c.get("/v1/ai-systems").json()}
    assert ids == {str(world["a1"].id)}
    assert c.get(f"/v1/ai-systems/{world['a1'].id}").status_code == 200
    for other in ("a2", "a3"):
        assert c.get(f"/v1/ai-systems/{world[other].id}").status_code == 404
        assert c.get(f"/v1/ai-systems/{world[other].id}/agents").status_code == 404
        assert c.get(f"/v1/ai-systems/{world[other].id}/hierarchy").status_code == 404
    # Writes are not reachable.
    assert (
        c.patch(f"/v1/ai-systems/{world['a1'].id}", json={"name": "x"}).status_code
        == 403
    )
    assert (
        c.post("/v1/ai-systems", json={"system_key": "k", "name": "n"}).status_code
        == 403
    )


def test_business_owner_incidents_reviews_exceptions(http, world):
    c = http(world["bo1"]["user_id"])
    titles = {i["title"] for i in c.get("/v1/incidents").json()["items"]}
    assert titles == {"inc-a1"}
    assert c.get(f"/v1/incidents?ai_system_id={world['a2'].id}").json()["items"] == []
    reviews = c.get("/v1/governance-reviews").json()["items"]
    assert {r["ai_system_id"] for r in reviews} == {str(world["a1"].id)}
    assert (
        c.get(f"/v1/governance-reviews?ai_system_id={world['a2'].id}").json()["items"]
        == []
    )
    other_review = (
        http(world["admin"]["user_id"])
        .get(f"/v1/governance-reviews?ai_system_id={world['a2'].id}")
        .json()["items"][0]["id"]
    )
    c = http(world["bo1"]["user_id"])
    assert c.get(f"/v1/governance-reviews/{other_review}").status_code == 404
    assert (
        c.post(
            f"/v1/governance-reviews/{other_review}/decide",
            json={"decision": "APPROVE", "decision_reason": "x"},
        ).status_code
        == 404
    )
    assert (
        c.get(f"/v1/ai-systems/{world['a2'].id}/control-assessments").status_code == 404
    )
    assert (
        c.get(f"/v1/ai-systems/{world['a1'].id}/control-assessments").status_code == 200
    )
    for item in c.get("/v1/governance-exceptions").json()["items"]:
        assert item["ai_system_id"] == str(world["a1"].id)


def test_business_owner_reports_and_findings(http, world):
    c = http(world["bo1"]["user_id"])
    a1, a2 = world["a1"].id, world["a2"].id
    assert c.get("/v1/reports/summary").status_code == 403  # org-wide aggregate
    assert c.get(f"/v1/reports/summary?ai_system_id={a2}").status_code == 404
    assert c.get(f"/v1/reports/summary?ai_system_id={a1}").status_code == 200
    assert c.get(f"/v1/reports/ai-systems/{a2}").status_code == 404
    assert c.get("/v1/risk/findings").status_code == 403
    assert c.get(f"/v1/risk/findings?ai_system_id={a2}").status_code == 404
    assert c.get(f"/v1/risk/findings?ai_system_id={a1}").status_code == 200


def test_business_owner_exports_snapshots_and_other_surfaces_denied(http, world):
    c = http(world["bo1"]["user_id"])
    denied = [
        ("GET", "/v1/reports/snapshots"),
        ("POST", "/v1/reports/snapshots"),
        ("GET", f"/v1/reports/snapshots/{uuid.uuid4()}"),
        ("GET", f"/v1/reports/conversations/{uuid.uuid4()}"),
        ("GET", "/v1/finops/summary"),
        ("GET", "/v1/finops/export"),
        ("GET", "/v1/portfolio/ai-systems"),
        ("GET", "/v1/portfolio/export"),
        ("GET", "/v1/evidence-packages"),
        ("GET", "/v1/compliance/report"),
        ("POST", "/v1/compliance/export"),
        ("GET", "/v1/risk/overview"),
        ("GET", "/v1/organization/members"),
        ("GET", "/v1/pilots"),
        ("GET", "/v1/due-work"),
        ("GET", "/v1/runtime-audit/search"),
        ("GET", "/v1/registry/models"),
        ("GET", "/v1/policies/rules"),
        ("GET", "/v1/runtime-audit/search"),
    ]
    for method, path in denied:
        r = c.request(method, path, json={} if method == "POST" else None)
        assert r.status_code == 403, (method, path, r.status_code)


def test_zero_assignments_get_empty_not_org_wide(http, world):
    c = http(world["bo0"]["user_id"])
    assert c.get("/v1/ai-systems").json() == []
    assert c.get("/v1/incidents").json()["items"] == []
    assert c.get("/v1/governance-reviews").json()["items"] == []
    assert (
        c.get(f"/v1/reports/summary?ai_system_id={world['a1'].id}").status_code == 404
    )


def test_reassignment_takes_effect_on_next_request(http, world, gov, db_session):
    c = http(world["bo1"]["user_id"])
    assert len(c.get("/v1/ai-systems").json()) == 1
    gov.upsert_accountability(
        world["a1"].id,
        created_by="t",
        business_owner_membership_id=UUID(world["bo2"]["id"]),
    )
    assert c.get("/v1/ai-systems").json() == []
    assert c.get(f"/v1/ai-systems/{world['a1'].id}").status_code == 404
    c2 = http(world["bo2"]["user_id"])
    assert {s["id"] for s in c2.get("/v1/ai-systems").json()} == {
        str(world["a1"].id),
        str(world["a2"].id),
    }


def test_revoked_membership_loses_access(http, world, db_session):
    row = (
        db_session.query(OrganizationMembership)
        .filter_by(id=UUID(world["bo1"]["id"]))
        .one()
    )
    row.status = MembershipStatus.REVOKED.value
    db_session.commit()
    c = http(world["bo1"]["user_id"])
    assert c.get("/v1/ai-systems").status_code in (401, 403)


# --- Mixed roles: operation level --------------------------------------------


def test_business_owner_plus_unrelated_roles_stays_scoped(http, world, gov):
    for role in (
        R.FINANCIAL_OFFICER,
        R.COMPLIANCE_OFFICER,
        R.INFORMATION_SECURITY_OFFICER,
    ):
        uid = f"mixed-{role.value.lower()}"
        bo = _member(gov, R.BUSINESS_OWNER, uid)
        gov.upsert_accountability(
            world["a3"].id,
            created_by="t",
            business_owner_membership_id=UUID(bo["id"]),
        )
        _member(gov, role, uid)
        c = http(uid)
        # registry:read is not granted by the extra role -> still only a3.
        assert {s["id"] for s in c.get("/v1/ai-systems").json()} == {
            str(world["a3"].id)
        }
        # reassign a3 back so the next iteration is independent
        parked = _member(gov, R.BUSINESS_OWNER)
        gov.upsert_accountability(
            world["a3"].id,
            created_by="t",
            business_owner_membership_id=UUID(parked["id"]),
        )


def test_explicit_grant_widens_only_that_operation(http, world, gov):
    uid = "mixed-bo-fin"
    bo = _member(gov, R.BUSINESS_OWNER, uid)
    _member(gov, R.FINANCIAL_OFFICER, uid)
    gov.upsert_accountability(
        world["a3"].id, created_by="t", business_owner_membership_id=UUID(bo["id"])
    )
    c = http(uid)
    # finops:read is granted by the financial role: org-wide for that operation.
    assert c.get("/v1/finops/summary").status_code in (200, 400, 422)
    # registry stays scoped.
    assert {s["id"] for s in c.get("/v1/ai-systems").json()} == {str(world["a3"].id)}


def test_business_owner_plus_auditor_is_org_wide_only_where_auditor_grants(
    http, world, gov
):
    uid = "mixed-bo-auditor"
    bo = _member(gov, R.BUSINESS_OWNER, uid)
    _member(gov, R.AUDITOR, uid)
    gov.upsert_accountability(
        world["a3"].id, created_by="t", business_owner_membership_id=UUID(bo["id"])
    )
    c = http(uid)
    # AUDITOR lacks registry:read -> scoped to a3.
    assert {s["id"] for s in c.get("/v1/ai-systems").json()} == {str(world["a3"].id)}
    # AUDITOR grants incident:read org-wide -> all incidents.
    titles = {i["title"] for i in c.get("/v1/incidents").json()["items"]}
    assert {"inc-a1", "inc-a2", "inc-a3"} <= titles


def test_business_and_ai_owner_roles_union_per_operation(http, world, gov):
    uid = "dual-user"
    bo = _member(gov, R.BUSINESS_OWNER, uid)
    ao = _member(gov, R.AI_SYSTEM_OWNER, uid)
    gov.upsert_accountability(
        world["a2"].id, created_by="t", business_owner_membership_id=UUID(bo["id"])
    )
    gov.upsert_accountability(
        world["a3"].id, created_by="t", ai_system_owner_membership_id=UUID(ao["id"])
    )
    c = http(uid)
    # registry:read is granted by both roles -> union of both assignments.
    ids = {s["id"] for s in c.get("/v1/ai-systems").json()}
    assert ids == {str(world["a2"].id), str(world["a3"].id)}
    # exception:read is granted by BO only (not AI owner) -> only a2.
    excs = c.get("/v1/governance-exceptions").json()["items"]
    assert {e["ai_system_id"] for e in excs} == {str(world["a2"].id)}


# --- Platform / admin unaffected ---------------------------------------------


def test_admin_unaffected(http, world):
    c = http(world["admin"]["user_id"])
    assert len(c.get("/v1/ai-systems").json()) >= 3
    assert c.get("/v1/portfolio/summary").status_code == 200
    assert c.get("/v1/reports/summary").status_code == 200


# --- Financial / Compliance / Security least privilege -----------------------


def test_financial_officer_reads_finops_only(http, world):
    c = http(world["fin"]["user_id"])
    assert c.get("/v1/finops/summary").status_code in (200, 400, 422)
    for method, path in [
        ("GET", "/v1/ai-systems"),
        ("GET", "/v1/incidents"),
        ("GET", "/v1/governance-reviews"),
        ("GET", "/v1/risk/findings"),
        ("GET", "/v1/evidence-packages"),
        ("GET", "/v1/reports/summary"),
        ("GET", "/v1/organization/members"),
        ("POST", "/v1/finops/budgets"),
        ("GET", "/v1/portfolio/summary"),
        ("GET", "/v1/policies/rules"),
    ]:
        r = c.request(method, path, json={} if method == "POST" else None)
        assert r.status_code in (403, 404, 405), (method, path, r.status_code)


def test_compliance_officer_reads_metadata_only(http, world):
    c = http(world["comp"]["user_id"])
    assert c.get("/v1/governance-reviews").status_code == 200
    assert c.get("/v1/governance-exceptions").status_code == 200
    assert c.get("/v1/control-frameworks").status_code == 200
    for method, path in [
        ("GET", "/v1/incidents"),
        ("GET", "/v1/risk/findings"),
        ("GET", "/v1/finops/summary"),
        ("GET", "/v1/evidence-packages"),
        ("POST", "/v1/evidence-packages"),
        ("POST", "/v1/compliance/export"),
        ("GET", "/v1/reports/summary"),
        ("GET", "/v1/runtime-audit/search"),
        ("POST", f"/v1/governance-exceptions/{uuid.uuid4()}/approve"),
        ("POST", f"/v1/governance-reviews/{uuid.uuid4()}/decide"),
        ("POST", f"/v1/ai-systems/{world['a1'].id}/control-assessments"),
    ]:
        r = c.request(method, path, json={} if method == "POST" else None)
        assert r.status_code in (403, 404, 405), (method, path, r.status_code)


def test_security_officer_has_no_raw_incident_or_risk_access(http, world):
    c = http(world["sec"]["user_id"])
    for path in (
        "/v1/incidents",
        "/v1/risk/findings",
        "/v1/risk/overview",
        "/v1/evidence-packages",
        "/v1/runtime-audit/search",
        "/v1/governance-reviews",
    ):
        assert c.get(path).status_code == 403, path


def test_security_officer_gets_sanitized_projection(http, world, gov):
    base = (
        http(world["sec"]["user_id"])
        .get("/v1/dashboard/security/summary")
        .json()["widgets"]["incidents"]["data"]
    )
    gov.create_incident(
        world["a1"].id,
        reported_by="t",
        title="SECRET-TITLE",
        category="SECURITY",
        severity="CRITICAL",
        description="SECRET-DESC",
    )
    gov.create_incident(
        world["a2"].id, reported_by="t", title="x", category="FINANCIAL"
    )
    c = http(world["sec"]["user_id"])
    r = c.get("/v1/dashboard/security/summary")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "SECRET" not in r.text
    inc = body["widgets"]["incidents"]
    assert inc["state"] == "ready"
    # The schema is shared across tests: compare with a baseline taken before seeding.
    assert inc["data"]["open_total"] == base["open_total"] + 1  # FINANCIAL excluded
    assert inc["data"]["open_critical_high"] == base["open_critical_high"] + 1
    # New triage fields stay sanitized: identifiers and classification only.
    row = next(
        r
        for r in inc["data"]["needs_investigation"]
        if r["ai_system_id"] == str(world["a1"].id)
    )
    assert set(row) == {
        "incident_id",
        "severity",
        "category",
        "status",
        "ai_system_id",
        "ai_system_name",
        "created_at",
    }
    assert sum(n for d in inc["data"]["trend"] for n in d["by_severity"].values()) >= 1
    assert body["widgets"]["findings"]["state"] in ("ready", "no_data")
    # Other roles cannot read the projection.
    for who in ("bo1", "fin", "comp"):
        assert (
            http(world[who]["user_id"])
            .get("/v1/dashboard/security/summary")
            .status_code
            == 403
        )
    assert (
        http(world["admin"]["user_id"])
        .get("/v1/dashboard/security/summary")
        .status_code
        == 200
    )


def test_security_findings_and_control_gaps_use_configured_categories(
    http, world, db_session
):
    from rai_gateway.models.governance import (
        ControlAssessment,
        ControlFramework,
        ControlObjective,
        ControlRequirement,
    )
    from rai_gateway.models.risk_intelligence import RuntimeRiskFinding

    def read():
        r = http(world["sec"]["user_id"]).get("/v1/dashboard/security/summary")
        assert r.status_code == 200, r.text
        assert "SECRET" not in r.text
        return r.json()["widgets"]

    before = read()
    f0 = before["findings"].get("data", {"open_total": 0, "open_critical_high": 0})
    c0 = before["control_gaps"].get("data", {"applicable": 0, "gaps": 0})
    sid = world["a1"].id
    for category, status in (
        ("PROMPT_INJECTION", "OPEN"),  # counted
        ("prompt_injection", "RESOLVED"),  # resolved: not counted
        ("ANOMALY", "OPEN"),  # not configured as security
        (None, "OPEN"),
    ):
        db_session.add(
            RuntimeRiskFinding(
                ai_system_id=sid,
                finding_type="T",
                title="SECRET-FINDING",
                description="SECRET-DESC",
                severity="CRITICAL",
                status=status,
                category=category,
            )
        )
    fw = ControlFramework(
        framework_key=f"sec-{uuid.uuid4().hex[:6]}", name="F", created_by="t"
    )
    db_session.add(fw)
    db_session.flush()
    sec = ControlObjective(framework_id=fw.id, code="S", title="S", category="Security")
    gov_obj = ControlObjective(
        framework_id=fw.id, code="G", title="G", category="Governance"
    )
    db_session.add_all([sec, gov_obj])
    db_session.flush()
    for obj, status, key in (
        (sec, "SATISFIED", "S1"),
        (sec, "NOT_SATISFIED", "S2"),
        (gov_obj, "NOT_SATISFIED", "G1"),  # not a security control
    ):
        req = ControlRequirement(
            objective_id=obj.id, requirement_key=key, statement="SECRET-STATEMENT"
        )
        db_session.add(req)
        db_session.flush()
        db_session.add(
            ControlAssessment(
                ai_system_id=sid,
                control_requirement_id=req.id,
                applicability="REQUIRED",
                status=status,
                notes="SECRET-NOTES",
            )
        )
    db_session.commit()

    after = read()
    assert after["findings"]["state"] == "ready"
    assert after["findings"]["data"]["open_total"] == f0["open_total"] + 1
    assert (
        after["findings"]["data"]["open_critical_high"] == f0["open_critical_high"] + 1
    )
    assert after["control_gaps"]["state"] == "ready"
    cg = after["control_gaps"]["data"]
    assert cg["applicable"] == c0["applicable"] + 2
    assert cg["gaps"] == c0["gaps"] + 1
    assert any(g["requirement_key"] == "S2" for g in cg["gap_records"])
    assert not any(g["requirement_key"] == "G1" for g in cg["gap_records"])
    assert set(cg["gap_records"][0]) == {
        "ai_system_id",
        "ai_system_name",
        "requirement_key",
        "state",
    }


def test_cross_tenant_membership_does_not_leak_scope(http, world, gov, db_session):
    """Multi-tenant: a membership in tenant B never scopes or grants access in A."""
    from unittest.mock import patch

    from rai_gateway.tenancy.domain import TenancyMode
    from rai_gateway.tenancy.service import create_tenant, ensure_default_tenant

    tenant_a = ensure_default_tenant(db_session)
    tenant_b = create_tenant(db_session, slug="tenant-b", name="Tenant B")
    db_session.commit()
    uid = "two-tenant-bo"
    bo_a = _member(gov, R.BUSINESS_OWNER, uid)
    row_b = OrganizationMembership(
        user_id=uid,
        tenant_id=tenant_b.id,
        role=R.BUSINESS_OWNER.value,
        status=MembershipStatus.ACTIVE.value,
        created_by="t",
    )
    db_session.add(row_b)
    db_session.commit()
    db_session.refresh(row_b)
    # a1 assigned via the tenant-A membership; a2 mis-assigned via the tenant-B one.
    gov.upsert_accountability(
        world["a1"].id, created_by="t", business_owner_membership_id=UUID(bo_a["id"])
    )
    gov.upsert_accountability(
        world["a2"].id, created_by="t", business_owner_membership_id=row_b.id
    )
    other_tenant_only = OrganizationMembership(
        user_id="b-only",
        tenant_id=tenant_b.id,
        role=R.BUSINESS_OWNER.value,
        status=MembershipStatus.ACTIVE.value,
        created_by="t",
    )
    db_session.add(other_tenant_only)
    db_session.commit()

    with patch(
        "rai_gateway.tenancy.service.tenancy_mode", return_value=TenancyMode.MULTI
    ):
        c = http(uid)
        in_a = c.get("/v1/ai-systems", headers={"X-Tenant-ID": str(tenant_a.id)})
        assert {s["id"] for s in in_a.json()} == {str(world["a1"].id)}
        in_b = c.get("/v1/ai-systems", headers={"X-Tenant-ID": str(tenant_b.id)})
        # The system belongs to tenant A, so the wrong assignment shows nothing.
        assert in_b.status_code == 200 and in_b.json() == []
        # A tenant-B-only user asking for tenant A is not admitted to A's data.
        c = http("b-only")
        r = c.get("/v1/ai-systems", headers={"X-Tenant-ID": str(tenant_a.id)})
        assert r.status_code == 403


def test_real_session_token_exercises_guard_in_require_user(
    db_session, test_client, gov, registry
):
    """No dependency override: real JWT + session + membership + guard."""
    from datetime import datetime, timedelta, timezone

    from rai_gateway.auth.tokens import create_user_access_token, hash_token
    from rai_gateway.models.auth import AuthSession
    from rai_gateway.models.database import UserAccount

    _ensure_default_rbac_seed(db_session)
    uid = f"real-{uuid.uuid4().hex[:6]}"
    db_session.add(
        UserAccount(
            user_id=uid, email=f"{uid}@example.com", name="Real", status="active"
        )
    )
    db_session.commit()
    bo = _member(gov, R.BUSINESS_OWNER, uid)
    mine, other = _system(registry), _system(registry)
    gov.upsert_accountability(
        mine.id, created_by="t", business_owner_membership_id=UUID(bo["id"])
    )
    session = AuthSession(
        user_id=uid,
        refresh_token_hash=hash_token(uuid.uuid4().hex),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db_session.add(session)
    db_session.commit()
    token = create_user_access_token(
        email=f"{uid}@example.com", user_id=uid, session_id=session.id
    )
    headers = {"Authorization": f"Bearer {token}"}
    r = test_client.get("/v1/ai-systems", headers=headers)
    assert r.status_code == 200, r.text
    assert {s["id"] for s in r.json()} == {str(mine.id)}
    assert (
        test_client.get(f"/v1/ai-systems/{other.id}", headers=headers).status_code
        == 404
    )
    assert test_client.get("/v1/portfolio/summary", headers=headers).status_code == 403
    assert test_client.get("/v1/finops/summary", headers=headers).status_code == 403


def test_business_owner_approvals_are_scoped_and_reads_do_not_mutate(http, world):
    c = http(world["bo1"]["user_id"])
    assert c.get("/v1/approval-requests").json() == []
    assert c.get(f"/v1/approval-requests/{uuid.uuid4()}").status_code == 404
    # Cancel/create are write permissions the role does not hold and is not routed.
    assert (
        c.post(f"/v1/approval-requests/{uuid.uuid4()}/cancel", json={}).status_code
        == 403
    )
    # Roles without approvals:approve cannot decide.
    for who in ("fin", "sec", "comp"):
        r = http(world[who]["user_id"]).post(
            f"/v1/approval-requests/{uuid.uuid4()}/approve", json={}
        )
        assert r.status_code == 403


def _span(db, system_id, *, state, currency="USD", **amounts):
    from datetime import datetime, timezone

    from rai_gateway.models.metering import RuntimeMeteringSpan

    db.add(
        RuntimeMeteringSpan(
            ai_system_id=system_id,
            cost_state=state,
            currency=currency,
            started_at=datetime.now(timezone.utc),
            **amounts,
        )
    )
    db.commit()


def test_business_summary_is_scoped_and_costs_reconcile(http, world, gov, db_session):
    a1, a2 = world["a1"].id, world["a2"].id
    _span(db_session, a1, state="BILLED", billed_cost=10.0)
    _span(db_session, a1, state="METERED", metered_cost=5.0)
    _span(db_session, a1, state="ESTIMATED", estimated_cost=3.0)
    _span(db_session, a1, state="UNAVAILABLE")
    _span(db_session, a1, state="METERED", currency="EUR", metered_cost=7.0)
    _span(db_session, a2, state="BILLED", billed_cost=999.0)  # not bo1's system
    gov.create_incident(a1, reported_by="t", title="x", severity="HIGH")

    r = http(world["bo1"]["user_id"]).get("/v1/dashboard/business/summary?period=30d")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["ai_system_id"] for s in body["systems"]] == [str(a1)]
    # Digits on their own: a random id can contain 999.
    assert not re.search(r"\b999(\.0+)?\b", r.text) and str(a2) not in r.text
    cost = {c["currency"]: c for c in body["widgets"]["cost"]["data"]["by_currency"]}
    assert cost["USD"]["measured"] == 15.0  # billed + metered, not 30
    assert cost["USD"]["estimated"] == 3.0
    assert cost["USD"]["unpriced_spans"] == 1
    assert cost["EUR"]["measured"] == 7.0  # never summed into USD
    # world seeds one MEDIUM incident per system; a2's must not be counted.
    assert body["widgets"]["incidents"]["data"]["open_total"] == 2
    assert body["widgets"]["incidents"]["data"]["by_severity"] == {
        "MEDIUM": 1,
        "HIGH": 1,
    }


def test_business_summary_zero_assignments_and_other_roles(http, world):
    body = http(world["bo0"]["user_id"]).get("/v1/dashboard/business/summary").json()
    assert body["systems"] == []
    assert body["widgets"]["systems"]["state"] == "no_data"
    # Not the AI owner view, and not reachable by other profiles.
    assert (
        http(world["bo1"]["user_id"]).get("/v1/dashboard/owner/summary").status_code
        == 403
    )
    for who in ("fin", "sec", "comp"):
        c = http(world[who]["user_id"])
        assert c.get("/v1/dashboard/business/summary").status_code == 403
        assert c.get("/v1/dashboard/owner/summary").status_code == 403
    assert (
        http(world["bo1"]["user_id"])
        .get("/v1/dashboard/business/summary?period=9y")
        .status_code
        == 422
    )


def test_owner_summary_uses_ai_owner_assignment_only(http, world):
    body = http(world["aso"]["user_id"]).get("/v1/dashboard/owner/summary").json()
    assert [s["ai_system_id"] for s in body["systems"]] == [str(world["a1"].id)]
    assert (
        http(world["aso"]["user_id"]).get("/v1/dashboard/business/summary").status_code
        == 403
    )


def _posture(http, world):
    return (
        http(world["comp"]["user_id"])
        .get("/v1/dashboard/compliance/summary")
        .json()["widgets"]
    )


def test_compliance_summary_denominators(http, world, db_session):
    from datetime import datetime, timedelta, timezone

    from rai_gateway.models.governance import (
        ControlAssessment,
        ControlFramework,
        ControlMapping,
        ControlObjective,
        ControlRequirement,
        GovernanceException,
    )

    before = _posture(http, world)["controls"].get(
        "data",
        {
            "overall": {"applicable": 0, "counts": {}, "gaps": 0},
            "records_without_framework_mapping": 0,
        },
    )
    before_work = _posture(http, world)["governance_work"]["data"]
    fw = ControlFramework(
        framework_key=f"int-{uuid.uuid4().hex[:6]}", name="Internal", created_by="t"
    )
    db_session.add(fw)
    db_session.flush()
    obj = ControlObjective(framework_id=fw.id, code="O1", title="O", category="C")
    db_session.add(obj)
    db_session.flush()
    reqs = []
    for k in range(7):
        r = ControlRequirement(
            objective_id=obj.id, requirement_key=f"R{k}", statement="s"
        )
        db_session.add(r)
        reqs.append(r)
    db_session.flush()
    # Same requirement mapped to two frameworks: counted once overall, once in each.
    for fwname in ("NIST AI RMF", "ISO/IEC 42001"):
        db_session.add(
            ControlMapping(
                internal_requirement_id=reqs[0].id,
                external_framework=fwname,
                external_requirement_id="x",
            )
        )
    sid = world["a1"].id
    past = datetime.now(timezone.utc) - timedelta(days=1)
    spec = [
        ("REQUIRED", "SATISFIED", None),  # satisfied
        ("REQUIRED", "SATISFIED", past),  # expired -> not satisfied
        ("REQUIRED", "NOT_ASSESSED", None),  # unassessed counts in denominator
        ("REQUIRED", "EXCEPTION_APPROVED", None),  # not satisfied, own bucket
        ("NOT_APPLICABLE", "NOT_APPLICABLE", None),  # excluded
        ("CONDITIONAL", "NOT_ASSESSED", None),  # unresolved conditional: excluded
        ("OPTIONAL", "NOT_ASSESSED", None),  # excluded
    ]
    for r, (applic, status, until) in zip(reqs, spec):
        db_session.add(
            ControlAssessment(
                ai_system_id=sid,
                control_requirement_id=r.id,
                applicability=applic,
                status=status,
                valid_until=until,
            )
        )
    db_session.add(
        GovernanceException(
            ai_system_id=sid,
            business_justification="SECRET-JUSTIFICATION",
            requester="t",
            status="APPROVED",
            valid_until=datetime.now(timezone.utc) + timedelta(days=3),
        )
    )
    db_session.commit()

    r = http(world["comp"]["user_id"]).get("/v1/dashboard/compliance/summary")
    assert r.status_code == 200, r.text
    assert "SECRET" not in r.text
    controls = r.json()["widgets"]["controls"]["data"]
    overall, base = controls["overall"], before["overall"]

    def delta(bucket):
        return overall["counts"].get(bucket, 0) - base["counts"].get(bucket, 0)

    assert overall["applicable"] - base["applicable"] == 4
    assert delta("satisfied") == 1
    assert delta("expired") == 1
    assert delta("unassessed") == 1
    assert delta("exception_approved") == 1  # never counted as satisfied
    assert overall["gaps"] - base["gaps"] == 2  # expired + unassessed
    assert delta("conditional_unresolved") == 1  # excluded from the denominator
    assert delta("excluded_not_applicable") == 1
    assert delta("excluded_optional") == 1
    # New per-system and per-record views: identifiers and states only.
    assert controls["by_system"] and set(controls["by_system"][0]) == {
        "ai_system_id",
        "name",
        "applicable",
        "satisfied",
        "gaps",
    }
    for rec in controls["gap_records"]:
        assert set(rec) == {
            "ai_system_id",
            "ai_system_name",
            "requirement_key",
            "state",
        }
        assert rec["state"] in {
            "not_satisfied",
            "partially_satisfied",
            "expired",
            "unassessed",
        }
    # R0 is mapped to two frameworks: reported in each, counted once overall.
    assert {"NIST AI RMF", "ISO/IEC 42001"} <= set(controls["by_framework"])
    assert (
        controls["records_without_framework_mapping"]
        - before["records_without_framework_mapping"]
        == 6
    )
    work = r.json()["widgets"]["governance_work"]["data"]
    assert any(d["kind"] == "exception_expiry" for d in work["upcoming"])
    for d in work["upcoming"]:
        assert set(d) == {"kind", "due_at", "overdue", "ai_system_id", "ai_system_name"}
    asr = r.json()["widgets"]["assurance"]
    if asr["state"] == "ready":
        assert {"ai_system_id", "name", "status"} == set(asr["data"]["by_system"][0])
    assert (
        work["exceptions"]["approved_expiring_within_horizon"]
        - before_work["exceptions"]["approved_expiring_within_horizon"]
        == 1
    )
    evidence = r.json()["widgets"]["evidence"]
    assert evidence["state"] == "ready"
    refs = evidence["data"]
    assert refs["basis"] == "assessment.evidence_refs recorded"
    assert refs["citing_evidence"] <= refs["satisfied_controls"]
    for who in ("bo1", "fin", "sec"):
        assert (
            http(world[who]["user_id"])
            .get("/v1/dashboard/compliance/summary")
            .status_code
            == 403
        )


def test_empty_posture_has_no_rate_not_zero():
    from rai_gateway.dashboard.compliance import _tally

    empty = _tally([])
    assert empty["applicable"] == 0 and empty["satisfaction_rate"] is None
    only_excluded = _tally(["excluded_optional", "conditional_unresolved"])
    assert (
        only_excluded["applicable"] == 0 and only_excluded["satisfaction_rate"] is None
    )


# --- Phase 3 metrics with authoritative sources ------------------------------


def test_assurance_coverage_matches_report_definition(
    http, world, db_session, registry
):
    """Valid / registered; expired VALID is expired; no record is unassessed."""
    from datetime import datetime, timedelta, timezone

    from rai_gateway.models.evaluations import AssuranceRecord

    c = http(world["comp"]["user_id"])
    base = c.get("/v1/dashboard/compliance/summary").json()["widgets"]["assurance"][
        "data"
    ]
    past = datetime.now(timezone.utc) - timedelta(days=1)

    def _version(system):
        agent = registry.create_agent(
            system.id, agent_key=f"ag-{uuid.uuid4().hex[:6]}", name="A", created_by="t"
        )
        return registry.create_agent_version(agent.id, created_by="t").id

    db_session.add_all(
        [
            AssuranceRecord(
                ai_system_id=world["a1"].id,
                agent_version_id=_version(world["a1"]),
                environment="prod",
                created_by="t",
                status="VALID",
            ),
            AssuranceRecord(
                ai_system_id=world["a2"].id,
                agent_version_id=_version(world["a2"]),
                environment="prod",
                created_by="t",
                status="VALID",
                valid_until=past,  # lapsed: must not count as valid
            ),
        ]
    )
    db_session.commit()
    data = c.get("/v1/dashboard/compliance/summary").json()["widgets"]["assurance"][
        "data"
    ]
    assert data["valid"] == base["valid"] + 1
    assert (
        data["by_status"].get("EXPIRED", 0) == base["by_status"].get("EXPIRED", 0) + 1
    )
    assert data["unassessed"] == base["unassessed"] - 2
    assert data["coverage_pct"] == round(
        100 * data["valid"] / data["registered_systems"], 2
    )

    # Same number as the Reports assurance view for an org-wide reader.
    rep = http(world["admin"]["user_id"]).get("/v1/reports/assurance").json()
    assert rep["assurance_coverage_pct"] == data["coverage_pct"]
    assert rep["valid_assurance"] == data["valid"]


def test_security_gateway_traffic_is_aggregate_and_no_data_is_not_zero(
    http, world, db_session
):
    from datetime import datetime, timezone

    from rai_gateway.models.network_bypass import ObservedConnectionEvent

    c = http(world["sec"]["user_id"])
    first = c.get("/v1/dashboard/security/summary").json()["widgets"]["gateway_traffic"]
    if first["state"] == "no_data":  # nothing observed is not 0% coverage
        assert "share_pct" not in first
    now = datetime.now(timezone.utc)
    for i, used in enumerate((True, True, True, False)):
        db_session.add(
            ObservedConnectionEvent(
                observed_at=now,
                destination_hostname=f"SECRET-HOST-{i}.example",
                gateway_used=used,
                provider_guess="OPENAI",
                classifier_version="t",
                dedup_key=f"dash-{uuid.uuid4()}",
            )
        )
    db_session.commit()
    r = c.get("/v1/dashboard/security/summary")
    assert "SECRET-HOST" not in r.text  # no destinations or connection rows
    traffic = r.json()["widgets"]["gateway_traffic"]
    assert traffic["state"] == "ready"
    d = traffic["data"]
    assert d["via_gateway"] >= 3 and d["direct"] >= 1
    assert d["share_pct"] == round(
        100 * d["via_gateway"] / d["observed_ai_connections"], 1
    )
    assert set(d) == {
        "share_pct",
        "observed_ai_connections",
        "via_gateway",
        "direct",
        "unclassified_ai_destinations",
        "last_observed_at",
    }
