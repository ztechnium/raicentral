"""Per-system scoping for AI system owners and business owners.

A caller whose only organization roles are ``AI_SYSTEM_OWNER`` and/or
``BUSINESS_OWNER`` is *owner-scoped*: they can see and change only the AI
systems whose accountability record names one of their memberships as
``ai_system_owner_membership_id`` (AI system owner) or
``business_owner_membership_id`` (business owner). Each role is matched against
its own accountability column; one is never substituted for the other, and the
allowed sets are unioned.

Any other legacy role (organization admin, RAI officer, auditor, technical
owner, ...) keeps its existing organization-wide access. Roles are additive, so
a user who also holds one of those roles is not scoped. Platform admins are
never scoped.

The roles added for role-based dashboards (``FINANCIAL_OFFICER``,
``INFORMATION_SECURITY_OFFICER``, ``COMPLIANCE_OFFICER``) never widen scope: they
are ignored when deciding whether a caller is owner-scoped, so granting one to
an owner cannot unlock every system. Their own data access is limited by the
permissions they carry.

Out-of-scope systems are reported as *not found*, not forbidden, so ownership
of other systems is not disclosed.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.core.principal import Principal
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.models.governance import (
    AISystemAccountability,
    OrganizationMembership,
)
from rai_gateway.registry.errors import NotFoundError

_OWNER_ROLE = GovernanceRole.AI_SYSTEM_OWNER.value
_BUSINESS_ROLE = GovernanceRole.BUSINESS_OWNER.value
_SCOPED_ROLES = frozenset({_OWNER_ROLE, _BUSINESS_ROLE})
# Roles that must never remove an owner restriction (see module docstring).
_NON_WIDENING_ROLES = frozenset(
    {
        GovernanceRole.FINANCIAL_OFFICER.value,
        GovernanceRole.INFORMATION_SECURITY_OFFICER.value,
        GovernanceRole.COMPLIANCE_OFFICER.value,
    }
)


def _is_scoped_role_set(roles) -> bool:
    effective = set(roles) - _NON_WIDENING_ROLES
    return bool(effective) and effective <= _SCOPED_ROLES


def is_owner_scoped(tenant: TenantContext) -> bool:
    """True when the caller may only access the systems they own."""
    if tenant.principal.is_platform_admin():
        return False
    return _is_scoped_role_set(tenant.roles)


def owner_membership_ids(db: Session, tenant: TenantContext) -> list[UUID]:
    """The caller's own AI_SYSTEM_OWNER membership ids."""
    if not tenant.membership_ids:
        return []
    rows = (
        db.query(OrganizationMembership.id)
        .filter(
            OrganizationMembership.id.in_(tenant.membership_ids),
            OrganizationMembership.role == _OWNER_ROLE,
        )
        .all()
    )
    return [row[0] for row in rows]


def business_membership_ids(db: Session, tenant: TenantContext) -> list[UUID]:
    """The caller's own BUSINESS_OWNER membership ids."""
    if not tenant.membership_ids:
        return []
    rows = (
        db.query(OrganizationMembership.id)
        .filter(
            OrganizationMembership.id.in_(tenant.membership_ids),
            OrganizationMembership.role == _BUSINESS_ROLE,
        )
        .all()
    )
    return [row[0] for row in rows]


def _accountable_system_ids(
    db: Session, owner_ids: list[UUID], business_ids: list[UUID]
) -> set[UUID]:
    """Systems whose accountability names one of the given memberships.

    Each id list is matched against its own column only.
    """
    systems: set[UUID] = set()
    if owner_ids:
        rows = (
            db.query(AISystemAccountability.ai_system_id)
            .filter(AISystemAccountability.ai_system_owner_membership_id.in_(owner_ids))
            .all()
        )
        systems |= {row[0] for row in rows}
    if business_ids:
        rows = (
            db.query(AISystemAccountability.ai_system_id)
            .filter(
                AISystemAccountability.business_owner_membership_id.in_(business_ids)
            )
            .all()
        )
        systems |= {row[0] for row in rows}
    return systems


def owned_system_ids(db: Session, tenant: TenantContext) -> set[UUID]:
    """Ids of the AI systems the caller is accountable for (owner or business)."""
    return _accountable_system_ids(
        db, owner_membership_ids(db, tenant), business_membership_ids(db, tenant)
    )


def route_scope_override(user_id: str) -> tuple[bool, set[UUID] | None]:
    """Scope computed for the current route by ``core.profile_guard``.

    Returns ``(True, systems_or_None)`` when the guard decided the scope for this
    request and caller (operation-level: it depends on which role grants the
    route's permission), else ``(False, None)`` and the legacy rule applies.
    """
    from rai_gateway.core.authorization import get_current_request_state

    state = get_current_request_state()
    decided = getattr(state, "rai_route_scope", None) if state is not None else None
    if decided is None or decided[0] != user_id:
        return False, None
    return True, decided[1]


def scoped_system_ids(db: Session, tenant: TenantContext) -> set[UUID] | None:
    """Systems the caller is limited to, or ``None`` when they are not scoped."""
    if not tenant.principal.is_platform_admin():
        found, allowed = route_scope_override(tenant.user_id)
        if found:
            return allowed
    if not is_owner_scoped(tenant):
        return None
    return owned_system_ids(db, tenant)


def assert_system_access(db: Session, tenant: TenantContext, system_id: UUID) -> None:
    """Raise NotFoundError when an owner-scoped caller does not own the system."""
    allowed = scoped_system_ids(db, tenant)
    if allowed is not None and system_id not in allowed:
        raise NotFoundError("AI system", str(system_id))


def claim_system(db: Session, tenant: TenantContext, system_id: UUID) -> None:
    """Make an owner-scoped creator the owner of the system they just created.

    Without this a scoped owner could create a system and then lose access to it.
    Other roles create systems unowned, as before.
    """
    if not is_owner_scoped(tenant):
        return
    membership_ids = owner_membership_ids(db, tenant)
    if not membership_ids:
        return
    row = (
        db.query(AISystemAccountability)
        .filter(AISystemAccountability.ai_system_id == system_id)
        .first()
    )
    if row is None:
        row = AISystemAccountability(
            ai_system_id=system_id, created_by=tenant.user_id
        )
        db.add(row)
    row.ai_system_owner_membership_id = membership_ids[0]
    db.commit()


def scope_for_principal(db: Session, principal: Principal) -> set[UUID] | None:
    """Same rule as ``scoped_system_ids`` for endpoints that only have a Principal.

    Returns the owned system ids for an owner-scoped caller, else ``None``
    (not scoped, or no active membership, which the endpoint rejects itself).
    """
    from rai_gateway.core.authorization import _membership_currently_valid
    from rai_gateway.governance.domain import MembershipStatus

    if principal.is_platform_admin():
        return None
    found, allowed = route_scope_override(principal.user_id)
    if found:
        return allowed
    rows = (
        db.query(OrganizationMembership)
        .filter(
            OrganizationMembership.user_id == principal.user_id,
            OrganizationMembership.status == MembershipStatus.ACTIVE.value,
        )
        .all()
    )
    active = [m for m in rows if _membership_currently_valid(m)]
    if not active or not _is_scoped_role_set({m.role for m in active}):
        return None
    return _accountable_system_ids(
        db,
        [m.id for m in active if m.role == _OWNER_ROLE],
        [m.id for m in active if m.role == _BUSINESS_ROLE],
    )
