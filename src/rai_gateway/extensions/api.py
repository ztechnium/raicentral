"""Admin discovery API for registered extensions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_platform_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.principal import Principal
from rai_gateway.extensions.entitlements import EntitlementService
from rai_gateway.extensions.registry import get_extension_registry

router = APIRouter(tags=["extensions"], include_in_schema=False)


def _extension_payload(
    *,
    manifest_dict: dict[str, Any],
    entitlements: EntitlementService,
    extension_id: str,
) -> dict[str, Any]:
    payload = dict(manifest_dict)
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


@router.get("/admin/api/extensions")
def list_extensions(
    _: Principal = Depends(require_platform_permission("settings:read")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    entitlements = EntitlementService(db)
    return [
        _extension_payload(
            manifest_dict=manifest.to_dict(),
            entitlements=entitlements,
            extension_id=manifest.extension_id,
        )
        for manifest in get_extension_registry().list()
    ]


@router.get("/admin/api/extensions/{extension_id}")
def get_extension(
    extension_id: str,
    _: Principal = Depends(require_platform_permission("settings:read")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    manifest = get_extension_registry().get(extension_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail={"error": "EXTENSION_NOT_FOUND"})
    entitlements = EntitlementService(db)
    return _extension_payload(
        manifest_dict=manifest.to_dict(),
        entitlements=entitlements,
        extension_id=extension_id,
    )
