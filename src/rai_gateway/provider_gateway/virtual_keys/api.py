"""HTTP API for gateway virtual keys (RAI-WP20 / ZTEC-422)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.observability import generate_trace_id, log_admin_audit
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.identity.errors import IdentityError, NotFoundError
from rai_gateway.identity.service import RuntimeIdentityService
from rai_gateway.provider_gateway.virtual_keys.service import (
    VirtualKeyError,
    VirtualKeyService,
)

router = APIRouter(prefix="/v1/providers/virtual-keys", tags=["provider-virtual-keys"])


class VirtualKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    runtime_identity_id: UUID
    allowed_providers: list[str] = Field(default_factory=list)
    allowed_models: list[str] = Field(default_factory=list)
    allowed_environments: list[str] = Field(default_factory=list)
    rpm_limit: int | None = Field(default=None, ge=1)
    tpm_limit: int | None = Field(default=None, ge=1)
    budget_token_limit: int | None = Field(default=None, ge=1)
    budget_window_seconds: int = Field(default=3600, ge=60)
    expires_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_by: str | None = None


class VirtualKeyRevoke(BaseModel):
    reason: str | None = None
    revoked_by: str | None = None


def _http_error(exc: VirtualKeyError) -> HTTPException:
    status = 400
    if exc.code in {"VIRTUAL_KEY_NOT_FOUND", "IDENTITY_NOT_FOUND"}:
        status = 404
    elif exc.code in {
        "VIRTUAL_KEY_RPM_EXCEEDED",
        "VIRTUAL_KEY_TPM_EXCEEDED",
    }:
        status = 429
    elif exc.code == "VIRTUAL_KEY_BUDGET_EXCEEDED":
        status = 403
    elif exc.code in {
        "IDENTITY_INACTIVE",
        "IDENTITY_ENVIRONMENT_MISMATCH",
        "UNKNOWN_PROVIDER",
        "UNKNOWN_MODEL",
        "MODEL_PROVIDER_MISMATCH",
        "INVALID_METADATA",
        "INVALID_NAME",
        "INVALID_RPM",
        "INVALID_TPM",
        "INVALID_BUDGET",
        "INVALID_EXPIRY",
    }:
        status = 400 if exc.code != "IDENTITY_INACTIVE" else 409
    return HTTPException(
        status_code=status, detail={"code": exc.code, "message": exc.message}
    )


def _audit_role(tenant: TenantContext) -> str:
    return ",".join(tenant.roles) if tenant.roles else "member"


def _require_identity(db: Session, identity_id: UUID) -> None:
    try:
        RuntimeIdentityService(db).get_runtime_identity(identity_id)
    except NotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "IDENTITY_NOT_FOUND", "message": exc.message},
        ) from exc
    except IdentityError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.error_code, "message": exc.message},
        ) from exc


@router.get("")
def list_virtual_keys(
    runtime_identity_id: UUID | None = None,
    status: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    search: str | None = Query(default=None),
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("virtual_keys:read")),
) -> dict[str, Any]:
    if runtime_identity_id is not None:
        _require_identity(db, runtime_identity_id)
    items = VirtualKeyService(db).list_keys(
        runtime_identity_id=runtime_identity_id,
        tenant_id=tenant.tenant_id,
        status=status,
        provider=provider,
        search=search,
    )
    return {"virtual_keys": [k.to_dict() for k in items]}


@router.post("", status_code=201)
def create_virtual_key(
    body: VirtualKeyCreate,
    response: Response,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("virtual_keys:issue")),
) -> dict[str, Any]:
    _require_identity(db, body.runtime_identity_id)
    try:
        issued = VirtualKeyService(db).issue(
            name=body.name,
            runtime_identity_id=body.runtime_identity_id,
            created_by=tenant.user_id,
            allowed_providers=body.allowed_providers,
            allowed_models=body.allowed_models,
            allowed_environments=body.allowed_environments,
            rpm_limit=body.rpm_limit,
            tpm_limit=body.tpm_limit,
            budget_token_limit=body.budget_token_limit,
            budget_window_seconds=body.budget_window_seconds,
            expires_at=body.expires_at,
            metadata=body.metadata,
            tenant_id=tenant.tenant_id,
        )
    except VirtualKeyError as exc:
        log_admin_audit(
            trace_id=generate_trace_id(),
            actor_user_id=tenant.user_id,
            actor_role=_audit_role(tenant),
            action="virtual_key.issue_failed",
            target={
                "runtime_identity_id": str(body.runtime_identity_id),
                "code": exc.code,
            },
        )
        raise _http_error(exc) from exc
    response.headers["Cache-Control"] = "no-store"
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=tenant.user_id,
        actor_role=_audit_role(tenant),
        action="virtual_key.issued",
        target={
            "virtual_key_id": str(issued.view.id),
            "runtime_identity_id": str(issued.view.runtime_identity_id),
            "key_prefix": issued.view.key_prefix,
        },
    )
    return issued.to_dict()


@router.get("/{key_id}")
def get_virtual_key(
    key_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("virtual_keys:read")),
) -> dict[str, Any]:
    try:
        view = VirtualKeyService(db).get(key_id, tenant_id=tenant.tenant_id)
        _require_identity(db, view.runtime_identity_id)
        return view.to_dict()
    except VirtualKeyError as exc:
        raise _http_error(exc) from exc


@router.post("/{key_id}/revoke")
def revoke_virtual_key(
    key_id: UUID,
    body: VirtualKeyRevoke,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("virtual_keys:revoke")),
) -> dict[str, Any]:
    try:
        existing = VirtualKeyService(db).get(key_id, tenant_id=tenant.tenant_id)
        _require_identity(db, existing.runtime_identity_id)
        revoked = VirtualKeyService(db).revoke(
            key_id,
            reason=body.reason,
            revoked_by=tenant.user_id,
            tenant_id=tenant.tenant_id,
        )
    except VirtualKeyError as exc:
        raise _http_error(exc) from exc
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=tenant.user_id,
        actor_role=_audit_role(tenant),
        action="virtual_key.revoked",
        target={"virtual_key_id": str(key_id)},
        reason=body.reason,
    )
    return revoked.to_dict()


@router.get("/{key_id}/usage")
def virtual_key_usage(
    key_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("virtual_keys:read")),
) -> dict[str, Any]:
    try:
        view = VirtualKeyService(db).get(key_id, tenant_id=tenant.tenant_id)
        _require_identity(db, view.runtime_identity_id)
        return VirtualKeyService(db).usage_snapshot(key_id, tenant_id=tenant.tenant_id)
    except VirtualKeyError as exc:
        raise _http_error(exc) from exc
