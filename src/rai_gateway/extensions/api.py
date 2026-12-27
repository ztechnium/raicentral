"""Admin discovery API for registered extensions."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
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


@router.post("/admin/api/extensions/{extension_id}/license")
def apply_extension_license(
    extension_id: str,
    document: dict[str, Any] = Body(...),
    principal: Principal = Depends(require_platform_permission("settings:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Apply a signed license to a premium extension.

    A document that fails its checks changes nothing, so it cannot switch off a
    license that is already in place. Core governance never reads this state.
    """
    from rai_gateway.licensing.domain import LicenseDocument, LicenseStatus
    from rai_gateway.licensing.service import LicenseService
    from rai_gateway.licensing.signing import LicenseKeyMissingError
    from rai_gateway.models.database import AdminAudit
    from rai_gateway.models.tenancy import Tenant

    def refuse(code: str, message: str, status: int = 400) -> HTTPException:
        return HTTPException(
            status_code=status, detail={"error": code, "message": message}
        )

    manifest = get_extension_registry().get(extension_id)
    if manifest is None:
        raise refuse("EXTENSION_NOT_FOUND", "Extension is not installed", 404)
    try:
        license_document = LicenseDocument.from_dict(document)
        service = LicenseService(db)
        status = service.evaluate_status(license_document)
    except ValueError as exc:
        raise refuse("LICENSE_INVALID", str(exc)) from exc
    except LicenseKeyMissingError as exc:
        raise refuse("LICENSE_KEY_MISSING", str(exc), 503) from exc
    if status == LicenseStatus.INVALID:
        raise refuse("LICENSE_INVALID", "License signature is not valid")
    if (
        license_document.extension_id != extension_id
        or license_document.extension_version != manifest.version
    ):
        raise refuse("LICENSE_MISMATCH", "License is for another extension or version")
    if license_document.tenant_id is not None and not any(
        str(row.id) == license_document.tenant_id for row in db.query(Tenant.id)
    ):
        raise refuse("LICENSE_MISMATCH", "License is for another organization")

    status = service.apply_license(license_document)
    db.add(
        AdminAudit(
            trace_id=uuid.uuid4().hex,
            actor_user_id=principal.user_id,
            actor_role="platform",
            action="extension.license_applied",
            target={"extension_id": extension_id, "license_status": status.value},
        )
    )
    db.commit()
    entitlements = EntitlementService(db)
    return {
        "license_status": status.value,
        **_extension_payload(
            manifest_dict=manifest.to_dict(),
            entitlements=entitlements,
            extension_id=extension_id,
        ),
    }
