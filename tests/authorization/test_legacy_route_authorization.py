"""Operation-level authorization on legacy governance / portfolio / org routes.

Callers go through the real membership resolution, RBAC seed, profile guard and
handlers. Only token decoding is replaced (the principal is injected), and the
guard is invoked exactly where ``require_user`` invokes it.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import Depends, Request

from rai_gateway.core.authorization import (
    _apply_profile_guard,
    _store_principal,
    require_user,
)
from rai_gateway.core.database import get_db
from rai_gateway.core.principal import Principal
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.governance.service import GovernanceService
from rai_gateway.main import app
from rai_gateway.registry.service import RegistryService
from rai_gateway.services.admin_console import _ensure_default_rbac_seed

R = GovernanceRole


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


def test_unrelated_roles_cannot_use_governance_and_portfolio(http, gov):
    tech = _member(gov, R.TECHNICAL_OWNER)  # portfolio:read only
    c = http(tech["user_id"])
    assert c.get("/v1/portfolio/summary").status_code == 200
    # No governance_review / exception grants on this role.
    assert c.get("/v1/governance-reviews").status_code == 403
    assert c.get("/v1/governance-exceptions").status_code == 403
    assert c.post("/v1/portfolio/reports", json={}).status_code == 403
    assert c.post("/v1/portfolio/decisions", json={}).status_code == 403
    assert c.patch("/v1/organization/governance-profile", json={}).status_code == 403
    assert c.get("/v1/portfolio/export").status_code == 403


def test_auditor_is_read_only(http, gov):
    aud = _member(gov, R.AUDITOR)
    c = http(aud["user_id"])
    assert c.get("/v1/governance-exceptions").status_code == 200
    assert c.get("/v1/governance-reviews").status_code == 200
    r = c.post(f"/v1/governance-exceptions/{uuid.uuid4()}/approve", json={})
    assert r.status_code == 403
    assert c.post("/v1/portfolio/decisions", json={}).status_code == 403
    assert c.post("/v1/portfolio/report-schedules", json={}).status_code == 403


def test_org_admin_keeps_access(http, gov):
    adm = _member(gov, R.ORGANIZATION_ADMIN)
    c = http(adm["user_id"])
    for path in (
        "/v1/portfolio/summary",
        "/v1/governance-reviews",
        "/v1/governance-exceptions",
        "/v1/organization/governance-profile",
    ):
        assert c.get(path).status_code == 200, path


def test_mixed_role_does_not_unlock_unrelated_operation(http, gov):
    """Technical owner + auditor: auditor grants portfolio:report, not decisions."""
    uid = f"u-mixed-{uuid.uuid4().hex[:6]}"
    _member(gov, R.TECHNICAL_OWNER, uid)
    _member(gov, R.AUDITOR, uid)
    c = http(uid)
    assert c.get("/v1/portfolio/export").status_code != 403
    assert c.post("/v1/portfolio/decisions", json={}).status_code == 403


def test_unlisted_user_without_membership_is_unchanged(http):
    c = http(f"nobody-{uuid.uuid4().hex[:6]}")
    assert c.get("/v1/portfolio/summary").status_code == 403


def test_denial_is_audited_without_ids_or_payload(http, gov, monkeypatch):
    from rai_gateway.core import observability

    seen: list[dict] = []
    monkeypatch.setattr(observability, "log_admin_audit", lambda **kw: seen.append(kw))
    tech = _member(gov, R.TECHNICAL_OWNER)
    secret = uuid.uuid4()
    r = http(tech["user_id"]).post(
        f"/v1/governance-exceptions/{secret}/approve?token=s3cret", json={"x": "y"}
    )
    assert r.status_code == 403
    assert len(seen) == 1
    rec = seen[0]
    assert rec["action"] == "authz.route_denied"
    assert rec["actor_user_id"] == tech["user_id"]
    assert rec["target"] == {
        "method": "POST",
        "route": "/v1/governance-exceptions/{id}/approve",
        "required_permission": "exception:approve",
    }
    flat = repr(rec)
    assert (
        str(secret) not in flat and "s3cret" not in flat and "example.com" not in flat
    )


def test_allowed_request_is_not_audited(http, gov, monkeypatch):
    from rai_gateway.core import observability

    seen: list[dict] = []
    monkeypatch.setattr(observability, "log_admin_audit", lambda **kw: seen.append(kw))
    adm = _member(gov, R.ORGANIZATION_ADMIN)
    assert http(adm["user_id"]).get("/v1/portfolio/summary").status_code == 200
    assert seen == []


def test_dashboard_feature_flag_is_a_presentation_rollback_only(http, gov, monkeypatch):
    """Flag off: projections 404 and /auth/context says so; authorization stays on."""
    from rai_gateway.core.config import settings

    fin = _member(gov, R.FINANCIAL_OFFICER)
    c = http(fin["user_id"])
    assert c.get("/v1/auth/context").json()["features"] == {"role_dashboards": True}

    monkeypatch.setattr(settings, "role_dashboards_enabled", False)
    assert c.get("/v1/auth/context").json()["features"] == {"role_dashboards": False}
    adm = _member(gov, R.ORGANIZATION_ADMIN)
    ca = http(adm["user_id"])
    for path in (
        "/v1/dashboard/security/summary",
        "/v1/dashboard/compliance/summary",
        "/v1/dashboard/business/summary",
        "/v1/dashboard/owner/summary",
    ):
        assert ca.get(path).status_code == 404, path
    # Security is not feature-gated: a role without the permission is still refused.
    c = http(fin["user_id"])
    assert c.get("/v1/governance-reviews").status_code == 403
    assert c.get("/v1/incidents").status_code == 403

    monkeypatch.setattr(settings, "role_dashboards_enabled", True)
    ca = http(adm["user_id"])  # the client is shared; re-select the caller
    assert ca.get("/v1/dashboard/security/summary").status_code == 200
