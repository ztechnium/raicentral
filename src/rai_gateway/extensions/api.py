"""Admin discovery API for registered extensions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from rai_gateway.core.auth import AdminIdentity
from rai_gateway.core.database import get_db
from rai_gateway.extensions.entitlements import EntitlementService
from rai_gateway.extensions.registry import get_extension_registry
from rai_gateway.services.admin_console import require_admin

router = APIRouter(tags=["extensions"], include_in_schema=False)


@router.get("/admin/api/extensions")
def list_extensions(
    _: AdminIdentity = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    entitlements = EntitlementService(db)
    items: list[dict[str, Any]] = []
    for manifest in get_extension_registry().list():
        payload = manifest.to_dict()
        payload["active"] = entitlements.is_extension_active(manifest.extension_id)
        entitlement = entitlements.get_entitlement(manifest.extension_id)
        payload["entitlement"] = (
            None
            if entitlement is None
            else {
                "status": entitlement.status,
                "valid_from": entitlement.valid_from.isoformat()
                if entitlement.valid_from
                else None,
                "valid_to": entitlement.valid_to.isoformat()
                if entitlement.valid_to
                else None,
                "source": entitlement.source,
            }
        )
        items.append(payload)
    return items


@router.get("/admin/api/extensions/{extension_id}")
def get_extension(
    extension_id: str,
    _: AdminIdentity = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    manifest = get_extension_registry().get(extension_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail={"error": "EXTENSION_NOT_FOUND"})
    entitlements = EntitlementService(db)
    payload = manifest.to_dict()
    payload["active"] = entitlements.is_extension_active(extension_id)
    entitlement = entitlements.get_entitlement(extension_id)
    payload["entitlement"] = (
        None
        if entitlement is None
        else {
            "status": entitlement.status,
            "valid_from": entitlement.valid_from.isoformat()
            if entitlement.valid_from
            else None,
            "valid_to": entitlement.valid_to.isoformat()
            if entitlement.valid_to
            else None,
            "source": entitlement.source,
        }
    )
    return payload
