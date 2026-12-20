"""Per-system scoping for AI system owners.

A caller whose only organization role is ``AI_SYSTEM_OWNER`` is *owner-scoped*:
they can see and change only the AI systems whose accountability record names
one of their memberships as ``ai_system_owner_membership_id``.

Any other role (organization admin, RAI officer, auditor, technical owner, ...)
keeps its existing organization-wide access. Roles are additive, so a user who
also holds one of those roles is not scoped. Platform admins are never scoped.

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


def is_owner_scoped(tenant: TenantContext) -> bool:
    """True when the caller may only access the systems they own."""
    if tenant.principal.is_platform_admin():
        return False
    return bool(tenant.roles) and set(tenant.roles) == {_OWNER_ROLE}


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


def owned_system_ids(db: Session, tenant: TenantContext) -> set[UUID]:
    """Ids of the AI systems the caller owns."""
    membership_ids = owner_membership_ids(db, tenant)
    if not membership_ids:
        return set()
    rows = (
        db.query(AISystemAccountability.ai_system_id)
        .filter(
            AISystemAccountability.ai_system_owner_membership_id.in_(membership_ids)
        )
        .all()
    )
    return {row[0] for row in rows}


def scoped_system_ids(db: Session, tenant: TenantContext) -> set[UUID] | None:
    """Systems the caller is limited to, or ``None`` when they are not scoped."""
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
    rows = (
        db.query(OrganizationMembership)
        .filter(
            OrganizationMembership.user_id == principal.user_id,
            OrganizationMembership.status == MembershipStatus.ACTIVE.value,
        )
        .all()
    )
    active = [m for m in rows if _membership_currently_valid(m)]
    if not active or {m.role for m in active} != {_OWNER_ROLE}:
        return None
    ids = [m.id for m in active]
    found = (
        db.query(AISystemAccountability.ai_system_id)
        .filter(AISystemAccountability.ai_system_owner_membership_id.in_(ids))
        .all()
    )
    return {row[0] for row in found}
