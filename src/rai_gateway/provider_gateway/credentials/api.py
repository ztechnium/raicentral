"""HTTP API for customer-owned provider credential connections (BYOK)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.observability import generate_trace_id, log_admin_audit
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.identity.errors import NotFoundError
from rai_gateway.identity.service import RuntimeIdentityService
from rai_gateway.models.provider_credentials import (
    ProviderCredentialGrant,
    ProviderCredentialRef,
)
from rai_gateway.provider_gateway.credentials.domain import (
    GrantStatus,
    ProviderCredentialStatus,
    ProviderCredentialType,
    SecretBackend,
    normalize_provider_name,
)
from rai_gateway.provider_gateway.credentials.secret_resolver import (
    SecretResolutionError,
    default_secret_resolver,
)
from rai_gateway.provider_gateway.credentials.service import ProviderCredentialService
from rai_gateway.provider_gateway.credentials.validation import (
    CredentialValidationError,
    mask_secret_reference,
    validate_base_url_override,
    validate_secret_reference,
)
from rai_gateway.provider_gateway.model_management.service import KNOWN_PROVIDERS

router = APIRouter(
    prefix="/v1/providers/connections", tags=["provider-credential-connections"]
)


class ConnectionCreate(BaseModel):
    credential_key: str = Field(min_length=1, max_length=128)
    provider: str
    display_name: str | None = Field(default=None, max_length=128)
    credential_type: str = ProviderCredentialType.API_KEY.value
    secret_backend: str = SecretBackend.ENVIRONMENT.value
    secret_reference: str
    environment: str | None = None
    base_url_override: str | None = None


class GrantCreate(BaseModel):
    runtime_identity_id: UUID
    allowed_providers: list[str] = Field(default_factory=list)
    allowed_models: list[str] | None = None
    environment: str | None = None


class RotateRequest(BaseModel):
    pending_secret_reference: str


def _audit_role(tenant: TenantContext) -> str:
    return ",".join(tenant.roles) if tenant.roles else "member"


def _tenant_ok(row_tenant: UUID | None, tenant_id: UUID | None) -> bool:
    if tenant_id is None:
        return True
    if row_tenant is None:
        from rai_gateway.core.config import settings

        return (settings.tenancy_mode or "single").lower() != "multi"
    return str(row_tenant) == str(tenant_id)


def _serialize_ref(
    ref: ProviderCredentialRef, *, include_reference: bool
) -> dict[str, Any]:
    payload = {
        "id": str(ref.id),
        "credential_key": ref.credential_key,
        "provider": ref.provider,
        "credential_type": ref.credential_type,
        "secret_backend": ref.secret_backend,
        "environment": ref.environment,
        "status": ref.status,
        "active_version": ref.active_version,
        "last_validated_at": ref.last_validated_at.isoformat()
        if ref.last_validated_at
        else None,
        "created_at": ref.created_at.isoformat() if ref.created_at else None,
        "created_by": ref.created_by,
        "has_pending_rotation": bool(ref.pending_secret_reference),
        "secret_configured": bool(ref.secret_reference),
    }
    if include_reference:
        payload["secret_reference_masked"] = mask_secret_reference(ref.secret_reference)
    return payload


def _require_ref(
    db: Session, connection_id: UUID, tenant: TenantContext
) -> ProviderCredentialRef:
    ref = db.get(ProviderCredentialRef, connection_id)
    if ref is None or not _tenant_ok(ref.tenant_id, tenant.tenant_id):
        raise HTTPException(status_code=404, detail="provider connection not found")
    return ref


@router.get("")
def list_connections(
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:read")),
) -> dict[str, Any]:
    query = db.query(ProviderCredentialRef)
    if tenant.tenant_id is not None:
        from rai_gateway.core.config import settings

        if (settings.tenancy_mode or "single").lower() == "multi":
            query = query.filter(ProviderCredentialRef.tenant_id == tenant.tenant_id)
        else:
            query = query.filter(
                (ProviderCredentialRef.tenant_id == tenant.tenant_id)
                | (ProviderCredentialRef.tenant_id.is_(None))
            )
    rows = query.order_by(ProviderCredentialRef.created_at.desc()).all()
    items = []
    include_ref = tenant.has_permission("provider_credentials:manage")
    for ref in rows:
        item = _serialize_ref(ref, include_reference=include_ref)
        grants = (
            db.query(ProviderCredentialGrant)
            .filter(ProviderCredentialGrant.provider_credential_id == ref.id)
            .all()
        )
        item["grants"] = [
            {
                "id": str(g.id),
                "runtime_identity_id": str(g.runtime_identity_id),
                "status": g.status,
                "allowed_providers": list(g.allowed_providers or []),
                "allowed_models": list(g.allowed_models or [])
                if g.allowed_models
                else None,
                "environment": g.environment,
            }
            for g in grants
            if _tenant_ok(g.tenant_id, tenant.tenant_id)
        ]
        items.append(item)
    return {"connections": items}


@router.post("", status_code=201)
def create_connection(
    body: ConnectionCreate,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:manage")),
) -> dict[str, Any]:
    provider = normalize_provider_name(body.provider)
    if provider not in KNOWN_PROVIDERS and provider not in {
        "openai",
        "anthropic",
        "azure_openai",
        "google_ai",
        "vertex",
        "bedrock",
        "ollama",
    }:
        raise HTTPException(status_code=400, detail="unknown provider")
    try:
        secret_reference = validate_secret_reference(
            body.secret_backend, body.secret_reference
        )
        base_url = validate_base_url_override(body.base_url_override)
    except CredentialValidationError as exc:
        raise HTTPException(
            status_code=400, detail={"code": exc.code, "message": exc.message}
        ) from exc
    existing_query = db.query(ProviderCredentialRef).filter(
        ProviderCredentialRef.credential_key == body.credential_key
    )
    if tenant.tenant_id is not None:
        existing_query = existing_query.filter(
            (ProviderCredentialRef.tenant_id == tenant.tenant_id)
            | (ProviderCredentialRef.tenant_id.is_(None))
        )
    if existing_query.first() is not None:
        raise HTTPException(status_code=409, detail="credential_key already exists")
    ref = ProviderCredentialService(db).create_credential_ref(
        credential_key=body.credential_key.strip(),
        provider=provider,
        credential_type=body.credential_type,
        secret_backend=body.secret_backend.upper(),
        secret_reference=secret_reference,
        created_by=tenant.user_id,
        environment=body.environment,
        scope={"display_name": body.display_name or body.credential_key},
        base_url_override=base_url,
        tenant_id=tenant.tenant_id,
    )
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=tenant.user_id,
        actor_role=_audit_role(tenant),
        action="provider_connection.created",
        target={"connection_id": str(ref.id), "provider": provider},
    )
    return _serialize_ref(ref, include_reference=True)


@router.get("/readiness/{identity_id}")
def connection_readiness(
    identity_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:read")),
) -> dict[str, Any]:
    try:
        RuntimeIdentityService(db).get_runtime_identity(identity_id)
    except NotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="runtime identity not found"
        ) from exc
    grants = (
        db.query(ProviderCredentialGrant)
        .filter(ProviderCredentialGrant.runtime_identity_id == identity_id)
        .filter(ProviderCredentialGrant.status == GrantStatus.ACTIVE.value)
        .all()
    )
    ready = []
    for grant in grants:
        if not _tenant_ok(grant.tenant_id, tenant.tenant_id):
            continue
        ref = grant.credential_ref
        if ref is None or ref.status == ProviderCredentialStatus.REVOKED.value:
            continue
        if not _tenant_ok(ref.tenant_id, tenant.tenant_id):
            continue
        ready.append(
            {
                "grant_id": str(grant.id),
                "connection_id": str(ref.id),
                "provider": ref.provider,
                "status": ref.status,
            }
        )
    return {
        "runtime_identity_id": str(identity_id),
        "ready": bool(ready),
        "grants": ready,
    }


@router.get("/{connection_id}")
def get_connection(
    connection_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:read")),
) -> dict[str, Any]:
    ref = _require_ref(db, connection_id, tenant)
    return _serialize_ref(
        ref, include_reference=tenant.has_permission("provider_credentials:manage")
    )


@router.post("/{connection_id}/validate")
def validate_connection(
    connection_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:manage")),
) -> dict[str, Any]:
    ref = _require_ref(db, connection_id, tenant)
    try:
        default_secret_resolver().resolve(ref.secret_backend, ref.secret_reference)
        configured = True
        status = "configured"
    except SecretResolutionError:
        configured = False
        status = "missing_secret"
    if configured:
        ref.last_validated_at = datetime.now(timezone.utc)
        db.commit()
    return {
        "id": str(ref.id),
        "status": status,
        "configured": configured,
        "validated": False,
        "live_provider_call": False,
    }


@router.post("/{connection_id}/grants", status_code=201)
def grant_connection(
    connection_id: UUID,
    body: GrantCreate,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:manage")),
) -> dict[str, Any]:
    ref = _require_ref(db, connection_id, tenant)
    if not _tenant_ok(ref.tenant_id, tenant.tenant_id):
        raise HTTPException(status_code=404, detail="provider connection not found")
    try:
        RuntimeIdentityService(db).get_runtime_identity(body.runtime_identity_id)
    except NotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="runtime identity not found"
        ) from exc
    if ref.tenant_id is not None and tenant.tenant_id is not None:
        if str(ref.tenant_id) != str(tenant.tenant_id):
            raise HTTPException(status_code=404, detail="provider connection not found")
    existing_grant = (
        db.query(ProviderCredentialGrant)
        .filter(ProviderCredentialGrant.provider_credential_id == ref.id)
        .filter(ProviderCredentialGrant.runtime_identity_id == body.runtime_identity_id)
        .filter(ProviderCredentialGrant.status == GrantStatus.ACTIVE.value)
        .first()
    )
    if existing_grant is not None:
        raise HTTPException(status_code=409, detail="grant already exists")
    allowed = body.allowed_providers or [ref.provider]
    grant = ProviderCredentialService(db).grant_to_runtime(
        runtime_identity_id=body.runtime_identity_id,
        provider_credential_id=ref.id,
        allowed_providers=[normalize_provider_name(p) for p in allowed],
        created_by=tenant.user_id,
        allowed_models=body.allowed_models,
        environment=body.environment,
        tenant_id=tenant.tenant_id,
    )
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=tenant.user_id,
        actor_role=_audit_role(tenant),
        action="provider_connection.granted",
        target={
            "connection_id": str(ref.id),
            "grant_id": str(grant.id),
            "runtime_identity_id": str(body.runtime_identity_id),
        },
    )
    return {
        "id": str(grant.id),
        "runtime_identity_id": str(grant.runtime_identity_id),
        "provider_credential_id": str(grant.provider_credential_id),
        "status": grant.status,
    }


@router.post("/{connection_id}/rotate")
def rotate_connection(
    connection_id: UUID,
    body: RotateRequest,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:manage")),
) -> dict[str, Any]:
    ref = _require_ref(db, connection_id, tenant)
    try:
        pending = validate_secret_reference(
            ref.secret_backend, body.pending_secret_reference
        )
    except CredentialValidationError as exc:
        raise HTTPException(
            status_code=400, detail={"code": exc.code, "message": exc.message}
        ) from exc
    updated = ProviderCredentialService(db).begin_rotation(
        ref.id, pending_secret_reference=pending, actor=tenant.user_id
    )
    return _serialize_ref(updated, include_reference=True)


@router.post("/{connection_id}/revoke")
def revoke_connection(
    connection_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("provider_credentials:manage")),
) -> dict[str, Any]:
    ref = _require_ref(db, connection_id, tenant)
    ref.status = ProviderCredentialStatus.REVOKED.value
    db.query(ProviderCredentialGrant).filter(
        ProviderCredentialGrant.provider_credential_id == ref.id
    ).update({"status": GrantStatus.SUSPENDED.value})
    db.commit()
    db.refresh(ref)
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=tenant.user_id,
        actor_role=_audit_role(tenant),
        action="provider_connection.revoked",
        target={"connection_id": str(ref.id)},
    )
    return _serialize_ref(ref, include_reference=True)
