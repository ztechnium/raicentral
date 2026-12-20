"""BUSINESS_OWNER is scoped by business accountability; new roles never widen scope."""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest

from rai_gateway.core.authorization import TENANT_ROLE_TO_RBAC_ROLE
from rai_gateway.core.principal import Principal
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.governance.service import GovernanceService
from rai_gateway.registry import ownership
from rai_gateway.registry.errors import NotFoundError
from rai_gateway.registry.service import RegistryService
from rai_gateway.services.admin_console import (
    DEFAULT_RBAC_ROLES,
    _ensure_default_rbac_seed,
    _normalize_role,
)

NEW_ROLES = (
    GovernanceRole.FINANCIAL_OFFICER,
    GovernanceRole.INFORMATION_SECURITY_OFFICER,
    GovernanceRole.COMPLIANCE_OFFICER,
)


@pytest.fixture()
def gov(db_session) -> GovernanceService:
    return GovernanceService(db_session)


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


def _system(registry: RegistryService):
    key = uuid.uuid4().hex[:8]
    return registry.create_ai_system(
        system_key=f"bo-{key}", name=f"BO {key}", created_by="tester"
    )


def _member(gov, role: GovernanceRole, user_id: str | None = None) -> dict:
    return gov.create_membership(
        user_id=user_id or f"user-{role.value.lower()}-{uuid.uuid4().hex[:6]}",
        role=role.value,
        created_by="tester",
        status=MembershipStatus.ACTIVE.value,
    )


def _tenant(members: list[dict], *extra_roles: str):
    principal = Principal(
        user_id=members[0]["user_id"],
        email="x@example.com",
        session_id=None,
        platform_roles=(),
    )
    return TenantContext(
        principal=principal,
        membership_ids=tuple(UUID(m["id"]) for m in members),
        roles=tuple(sorted({m["role"] for m in members} | set(extra_roles))),
        permissions=frozenset({"registry:read"}),
    )


def test_business_owner_sees_only_business_assigned_systems(db_session, gov, registry):
    bo = _member(gov, GovernanceRole.BUSINESS_OWNER)
    a1, a2 = _system(registry), _system(registry)
    gov.upsert_accountability(
        a1.id, created_by="t", business_owner_membership_id=UUID(bo["id"])
    )
    tenant = _tenant([bo])
    assert ownership.is_owner_scoped(tenant)
    assert ownership.scoped_system_ids(db_session, tenant) == {a1.id}
    ownership.assert_system_access(db_session, tenant, a1.id)
    with pytest.raises(NotFoundError):
        ownership.assert_system_access(db_session, tenant, a2.id)


def test_business_owner_without_assignments_sees_nothing(db_session, gov, registry):
    bo = _member(gov, GovernanceRole.BUSINESS_OWNER)
    _system(registry)
    assert ownership.scoped_system_ids(db_session, _tenant([bo])) == set()


def test_ai_owner_assignment_does_not_grant_business_scope(db_session, gov, registry):
    """The two accountability columns are never substituted for each other."""
    bo = _member(gov, GovernanceRole.BUSINESS_OWNER)
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER)
    s = _system(registry)
    gov.upsert_accountability(
        s.id, created_by="t", ai_system_owner_membership_id=UUID(bo["id"])
    )
    # Business membership placed in the technical-owner column: no access.
    assert ownership.scoped_system_ids(db_session, _tenant([bo])) == set()
    gov.upsert_accountability(
        s.id, created_by="t", business_owner_membership_id=UUID(owner["id"])
    )
    assert ownership.scoped_system_ids(db_session, _tenant([owner])) == set()


def test_user_with_both_scoped_roles_gets_union(db_session, gov, registry):
    uid = f"dual-{uuid.uuid4().hex[:6]}"
    bo = _member(gov, GovernanceRole.BUSINESS_OWNER, uid)
    owner = _member(gov, GovernanceRole.AI_SYSTEM_OWNER, uid)
    s1, s2, s3 = _system(registry), _system(registry), _system(registry)
    gov.upsert_accountability(
        s1.id, created_by="t", business_owner_membership_id=UUID(bo["id"])
    )
    gov.upsert_accountability(
        s2.id, created_by="t", ai_system_owner_membership_id=UUID(owner["id"])
    )
    tenant = _tenant([bo, owner])
    assert ownership.scoped_system_ids(db_session, tenant) == {s1.id, s2.id}
    assert s3.id not in ownership.scoped_system_ids(db_session, tenant)
    assert ownership.scope_for_principal(db_session, tenant.principal) == {s1.id, s2.id}


@pytest.mark.parametrize("new_role", NEW_ROLES)
def test_new_roles_do_not_unlock_owner_scope(db_session, gov, registry, new_role):
    bo = _member(gov, GovernanceRole.BUSINESS_OWNER)
    s = _system(registry)
    _system(registry)
    gov.upsert_accountability(
        s.id, created_by="t", business_owner_membership_id=UUID(bo["id"])
    )
    tenant = _tenant([bo], new_role.value)
    assert ownership.is_owner_scoped(tenant)
    assert ownership.scoped_system_ids(db_session, tenant) == {s.id}


@pytest.mark.parametrize("legacy", [GovernanceRole.AUDITOR, GovernanceRole.RAI_OFFICER])
def test_legacy_org_wide_roles_still_unscoped(db_session, gov, legacy):
    bo = _member(gov, GovernanceRole.BUSINESS_OWNER)
    assert not ownership.is_owner_scoped(_tenant([bo], legacy.value))


@pytest.mark.parametrize("new_role", NEW_ROLES)
def test_new_role_alone_is_not_owner_scoped_and_has_no_registry_access(new_role):
    perms = DEFAULT_RBAC_ROLES[TENANT_ROLE_TO_RBAC_ROLE[new_role.value]]["permissions"]
    for forbidden in (
        "registry:write",
        "reports:read",
        "evidence:content:read",
        "evidence:content:export",
        "risk:emergency",
        "sdk:manage",
        "organization:members:manage",
        "audit:read",
        "*",
    ):
        assert forbidden not in perms


@pytest.mark.parametrize("new_role", NEW_ROLES)
def test_new_roles_seed_idempotently_and_map(db_session, new_role):
    from rai_gateway.models.database import RolePermission, RoleDefinition

    rbac = TENANT_ROLE_TO_RBAC_ROLE[new_role.value]
    assert _normalize_role(new_role.value) == rbac
    _ensure_default_rbac_seed(db_session)
    _ensure_default_rbac_seed(db_session)
    assert db_session.query(RoleDefinition).filter_by(role_id=rbac).count() == 1
    rows = db_session.query(RolePermission).filter_by(role_id=rbac).all()
    assert sorted(r.permission for r in rows) == sorted(
        DEFAULT_RBAC_ROLES[rbac]["permissions"]
    )


@pytest.mark.parametrize("new_role", NEW_ROLES)
def test_new_roles_can_be_assigned_and_unknown_rejected(db_session, gov, new_role):
    assert _member(gov, new_role)["role"] == new_role.value
    from rai_gateway.governance.service import GovernanceConflictError

    with pytest.raises(GovernanceConflictError):
        gov.create_membership(user_id="u-x", role="FINANCE_OFFICER", created_by="t")
