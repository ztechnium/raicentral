"""HTTP API for gateway virtual keys (RAI-WP20)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.database import get_db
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
    elif exc.code == "IDENTITY_INACTIVE":
        status = 409
    return HTTPException(
        status_code=status, detail={"code": exc.code, "message": exc.message}
    )


@router.get("")
def list_virtual_keys(
    runtime_identity_id: UUID | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    items = VirtualKeyService(db).list_keys(runtime_identity_id=runtime_identity_id)
    return {"virtual_keys": [k.to_dict() for k in items]}


@router.post("", status_code=201)
def create_virtual_key(
    body: VirtualKeyCreate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        issued = VirtualKeyService(db).issue(
            name=body.name,
            runtime_identity_id=body.runtime_identity_id,
            created_by=body.created_by,
            allowed_providers=body.allowed_providers,
            allowed_models=body.allowed_models,
            allowed_environments=body.allowed_environments,
            rpm_limit=body.rpm_limit,
            tpm_limit=body.tpm_limit,
            budget_token_limit=body.budget_token_limit,
            budget_window_seconds=body.budget_window_seconds,
            expires_at=body.expires_at,
            metadata=body.metadata,
        )
    except VirtualKeyError as exc:
        raise _http_error(exc) from exc
    return issued.to_dict()


@router.get("/{key_id}")
def get_virtual_key(key_id: UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return VirtualKeyService(db).get(key_id).to_dict()
    except VirtualKeyError as exc:
        raise _http_error(exc) from exc


@router.post("/{key_id}/revoke")
def revoke_virtual_key(
    key_id: UUID, body: VirtualKeyRevoke, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        return (
            VirtualKeyService(db)
            .revoke(key_id, reason=body.reason, revoked_by=body.revoked_by)
            .to_dict()
        )
    except VirtualKeyError as exc:
        raise _http_error(exc) from exc


@router.get("/{key_id}/usage")
def virtual_key_usage(key_id: UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return VirtualKeyService(db).usage_snapshot(key_id)
    except VirtualKeyError as exc:
        raise _http_error(exc) from exc
