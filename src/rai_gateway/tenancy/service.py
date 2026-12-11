"""Tenant registry and resolution service (RAI-WP39)."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from rai_gateway.core.config import settings
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.models.governance import (
    OrganizationGovernanceProfile,
    OrganizationMembership,
)
from rai_gateway.models.tenancy import Tenant
from rai_gateway.tenancy.domain import (
    DEFAULT_TENANT_SLUG,
    TenancyMode,
    TenantStatus,
)


def tenancy_mode() -> TenancyMode:
    raw = (getattr(settings, "tenancy_mode", None) or "single").strip().lower()
    if raw == TenancyMode.MULTI.value:
        return TenancyMode.MULTI
    return TenancyMode.SINGLE


def default_tenant_slug() -> str:
    return (
        getattr(settings, "default_tenant_slug", None) or DEFAULT_TENANT_SLUG
    ).strip() or DEFAULT_TENANT_SLUG


def ensure_default_tenant(db: Session) -> Tenant:
    """Idempotently create/return the default tenant for single-org migration."""
    slug = default_tenant_slug()
    existing = db.query(Tenant).filter(Tenant.slug == slug).first()
    if existing is not None:
        return existing

    profile = (
        db.query(OrganizationGovernanceProfile)
        .filter(OrganizationGovernanceProfile.singleton_key == "default")
        .first()
    )
    name = (profile.name if profile and profile.name else None) or "Default Tenant"
    tenant = Tenant(
        id=uuid4(),
        slug=slug,
        name=name,
        status=TenantStatus.ACTIVE.value,
        notes="Seeded from single-organization Community Edition profile",
    )
    db.add(tenant)
    db.flush()

    if profile is not None and getattr(profile, "tenant_id", None) is None:
        profile.tenant_id = tenant.id
        db.add(profile)

    memberships = db.query(OrganizationMembership).filter(
        OrganizationMembership.tenant_id.is_(None)
    )
    for membership in memberships:
        membership.tenant_id = tenant.id
        db.add(membership)

    db.flush()
    return tenant


def get_tenant(db: Session, tenant_id: UUID) -> Tenant | None:
    return db.query(Tenant).filter(Tenant.id == tenant_id).first()


def get_tenant_by_slug(db: Session, slug: str) -> Tenant | None:
    return db.query(Tenant).filter(Tenant.slug == slug).first()


def create_tenant(
    db: Session,
    *,
    slug: str,
    name: str,
    status: str = TenantStatus.ACTIVE.value,
    notes: str | None = None,
) -> Tenant:
    """Create a tenant. Rejects reserved subsidiary-style fields by API shape."""
    cleaned = slug.strip().lower()
    if not cleaned or "/" in cleaned:
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message="Invalid tenant slug",
        )
    if db.query(Tenant).filter(Tenant.slug == cleaned).first() is not None:
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message="Tenant slug already exists",
            details={"slug": cleaned},
        )
    tenant = Tenant(
        id=uuid4(),
        slug=cleaned,
        name=name.strip() or cleaned,
        status=status,
        notes=notes,
    )
    db.add(tenant)
    db.flush()
    return tenant


def resolve_tenant_for_memberships(
    db: Session,
    memberships: list[OrganizationMembership],
    *,
    requested_tenant_id: UUID | str | None = None,
) -> Tenant:
    """Pick the active tenant for this caller.

    Single mode always returns the default tenant (creating it if needed).
    Multi mode requires membership.tenant_id alignment; a requested id is only
    honored when the caller already has an active membership in that tenant.
    """
    mode = tenancy_mode()
    if mode == TenancyMode.SINGLE:
        return ensure_default_tenant(db)

    if not memberships:
        raise RaiException(
            error_code=ErrorCode.NOT_ALLOWED,
            message="No active membership",
        )

    # Backfill legacy nulls onto default tenant so multi can still boot.
    if any(m.tenant_id is None for m in memberships):
        ensure_default_tenant(db)
        db.expire_all()
        # reload tenant_ids
        ids = [m.id for m in memberships]
        memberships = (
            db.query(OrganizationMembership)
            .filter(OrganizationMembership.id.in_(ids))
            .all()
        )

    by_tenant: dict[UUID, list[OrganizationMembership]] = {}
    for membership in memberships:
        if membership.tenant_id is None:
            continue
        by_tenant.setdefault(membership.tenant_id, []).append(membership)

    if not by_tenant:
        raise RaiException(
            error_code=ErrorCode.NOT_ALLOWED,
            message="No tenant-bound membership",
        )

    chosen: UUID | None = None
    if requested_tenant_id is not None and str(requested_tenant_id).strip():
        try:
            requested = UUID(str(requested_tenant_id))
        except ValueError as exc:
            raise RaiException(
                error_code=ErrorCode.INVALID_REQUEST,
                message="Invalid X-Tenant-ID",
            ) from exc
        if requested not in by_tenant:
            raise RaiException(
                error_code=ErrorCode.NOT_ALLOWED,
                message="Cross-tenant access denied",
                details={"reason": "no_membership_for_requested_tenant"},
            )
        chosen = requested
    elif len(by_tenant) == 1:
        chosen = next(iter(by_tenant))
    else:
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message="X-Tenant-ID required when membership spans multiple tenants",
            details={"tenant_count": len(by_tenant)},
        )

    tenant = get_tenant(db, chosen)
    if tenant is None or tenant.status != TenantStatus.ACTIVE.value:
        raise RaiException(
            error_code=ErrorCode.NOT_ALLOWED,
            message="Tenant is not active",
            details={"tenant_id": str(chosen)},
        )
    return tenant


def tenant_is_active(tenant: Tenant, *, now: datetime | None = None) -> bool:
    _ = now or datetime.now(timezone.utc)
    return tenant.status == TenantStatus.ACTIVE.value
