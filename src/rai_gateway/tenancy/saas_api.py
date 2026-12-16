"""SaaS operator tenant hooks for raicentral-cloud (RAI-WP50 companion).

These routes are thin Core primitives. Lifecycle orchestration (quotas,
retention, onboarding tokens) lives in raicentral-cloud.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_platform_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.core.principal import Principal
from rai_gateway.tenancy.service import (
    create_tenant,
    export_tenant_summary,
    get_tenant,
    purge_tenant_record,
    seed_tenant_owner,
    serialize_tenant,
    set_tenant_status,
)

router = APIRouter(prefix="/admin/api/saas/tenants", tags=["saas-tenancy"])


class CreateTenantBody(BaseModel):
    slug: str
    name: str
    notes: str | None = None


class StatusBody(BaseModel):
    status: str


class OwnerBody(BaseModel):
    user_id: str = Field(min_length=1)
    email: str | None = None


@router.post("")
def saas_create_tenant(
    body: CreateTenantBody,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_permission("control:manage")),
) -> dict[str, Any]:
    _ = principal
    tenant = create_tenant(db, slug=body.slug, name=body.name, notes=body.notes)
    db.commit()
    return serialize_tenant(tenant)


@router.get("/{tenant_id}")
def saas_get_tenant(
    tenant_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_permission("control:manage")),
) -> dict[str, Any]:
    _ = principal
    tenant = get_tenant(db, tenant_id)
    if tenant is None:
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message="Tenant not found",
            details={"tenant_id": str(tenant_id)},
        )
    return serialize_tenant(tenant)


@router.patch("/{tenant_id}/status")
def saas_set_status(
    tenant_id: UUID,
    body: StatusBody,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_permission("control:manage")),
) -> dict[str, Any]:
    _ = principal
    tenant = set_tenant_status(db, tenant_id, body.status)
    db.commit()
    return serialize_tenant(tenant)


@router.post("/{tenant_id}/owner")
def saas_seed_owner(
    tenant_id: UUID,
    body: OwnerBody,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_permission("control:manage")),
) -> dict[str, Any]:
    membership = seed_tenant_owner(
        db,
        tenant_id,
        user_id=body.user_id,
        created_by=getattr(principal, "user_id", None) or "saas-provisioning",
    )
    db.commit()
    return {
        "user_id": membership.user_id,
        "role": membership.role,
        "status": membership.status,
        "tenant_id": str(membership.tenant_id),
        "email": body.email,
    }


@router.get("/{tenant_id}/export-summary")
def saas_export_summary(
    tenant_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_permission("control:manage")),
) -> dict[str, Any]:
    _ = principal
    return export_tenant_summary(db, tenant_id)


@router.delete("/{tenant_id}")
def saas_purge_tenant(
    tenant_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_permission("control:manage")),
) -> dict[str, Any]:
    _ = principal
    purge_tenant_record(db, tenant_id)
    db.commit()
    return {"purged": True, "tenant_id": str(tenant_id)}
