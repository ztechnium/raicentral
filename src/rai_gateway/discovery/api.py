"""REST API for discovery / shadow AI inventory (RAI-WP38)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import rai_gateway.models.discovery  # noqa: F401
from rai_gateway.core.authorization import (
    INSTANCE_ADMIN_ROLES,
    PLATFORM_ROLES,
    require_user,
)
from rai_gateway.core.database import get_db
from rai_gateway.core.principal import Principal
from rai_gateway.discovery.domain import (
    DEFAULT_MAX_FINDINGS_PER_SCAN,
    DEFAULT_MAX_INVENTORY,
)
from rai_gateway.discovery.errors import DiscoveryError
from rai_gateway.discovery.service import DiscoveryService
from rai_gateway.governance.domain import MembershipStatus
from rai_gateway.models.governance import OrganizationMembership

router = APIRouter(prefix="/v1/discovery", tags=["discovery"])


def _svc(db: Session = Depends(get_db)) -> DiscoveryService:
    return DiscoveryService(db)


def _actor(principal: Principal) -> str:
    return principal.user_id or principal.email or "unknown"


def _handle(exc: DiscoveryError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.error_code, "message": exc.message},
    )


def _require_active_membership(db: Session, user_id: str) -> None:
    row = (
        db.query(OrganizationMembership)
        .filter(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == MembershipStatus.ACTIVE.value,
        )
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=403,
            detail={"error": "NOT_ALLOWED", "message": "No active membership"},
        )


def _authorize(db: Session, principal: Principal, *, write: bool = False) -> None:
    roles = INSTANCE_ADMIN_ROLES if write else PLATFORM_ROLES
    is_platform = any(principal.has_platform_role(role) for role in roles)
    if not is_platform:
        _require_active_membership(db, principal.user_id)


class InventoryUpsert(BaseModel):
    asset_key: str
    name: str
    source: str = Field(description="MANUAL or SDK")
    provider: str | None = None
    destination_hostname: str | None = None
    runtime_identity_id: UUID | None = None
    ai_system_id: UUID | None = None
    metadata: dict[str, Any] | None = None


class BypassScanRequest(BaseModel):
    max_inventory: int = DEFAULT_MAX_INVENTORY
    max_findings: int = DEFAULT_MAX_FINDINGS_PER_SCAN


@router.get("/inventory")
def list_inventory(
    source: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: DiscoveryService = Depends(_svc),
):
    _authorize(db, principal)
    items = svc.list_inventory(source=source, status=status, limit=limit, offset=offset)
    return {"items": items, "limit": limit, "offset": offset}


@router.post("/inventory")
def upsert_inventory(
    payload: InventoryUpsert,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: DiscoveryService = Depends(_svc),
):
    _authorize(db, principal, write=True)
    try:
        return svc.upsert_inventory_item(
            created_by=_actor(principal), **payload.model_dump()
        )
    except DiscoveryError as exc:
        raise _handle(exc) from exc


@router.get("/inventory/{item_id}")
def get_inventory_item(
    item_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: DiscoveryService = Depends(_svc),
):
    _authorize(db, principal)
    try:
        return svc.get_inventory_item(item_id)
    except DiscoveryError as exc:
        raise _handle(exc) from exc


@router.get("/findings")
def list_findings(
    inventory_item_id: UUID | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: DiscoveryService = Depends(_svc),
):
    _authorize(db, principal)
    items = svc.list_findings(
        inventory_item_id=inventory_item_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.post("/bypass-scan")
def bypass_scan(
    payload: BypassScanRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: DiscoveryService = Depends(_svc),
):
    """Scan observed bypass events into discovery inventory/findings."""
    _authorize(db, principal, write=True)
    try:
        return svc.run_bypass_scan(
            created_by=_actor(principal),
            max_inventory=payload.max_inventory,
            max_findings=payload.max_findings,
        )
    except DiscoveryError as exc:
        raise _handle(exc) from exc
