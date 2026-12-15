"""REST API for runtime sandbox and peer trust (RAI-WP64)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import rai_gateway.models.runtime_sandbox  # noqa: F401
from rai_gateway.core.authorization import (
    INSTANCE_ADMIN_ROLES,
    PLATFORM_ROLES,
    require_user,
)
from rai_gateway.core.database import get_db
from rai_gateway.core.principal import Principal
from rai_gateway.governance.domain import MembershipStatus
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.runtime_sandbox.errors import SandboxError
from rai_gateway.runtime_sandbox.service import RuntimeSandboxService

router = APIRouter(prefix="/v1/runtime-sandbox", tags=["runtime-sandbox"])


def _svc(db: Session = Depends(get_db)) -> RuntimeSandboxService:
    return RuntimeSandboxService(db)


def _actor(principal: Principal) -> str:
    return principal.user_id or principal.email or "unknown"


def _handle(exc: SandboxError) -> HTTPException:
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


class ProfileCreate(BaseModel):
    profile_key: str
    name: str
    description: str | None = None
    constraints: dict[str, Any] | None = None


class SessionOpen(BaseModel):
    profile_id: UUID
    runtime_identity_id: UUID
    peer_runtime_identity_id: UUID | None = None
    ai_system_id: UUID | None = None
    metadata: dict[str, Any] | None = None


class PeerVerifyRequest(BaseModel):
    left_runtime_identity_id: UUID
    right_runtime_identity_id: UUID
    ai_system_id: UUID | None = None


class AuthorizeRequest(BaseModel):
    session_id: UUID
    action_kind: str = Field(
        description="FILE_READ|FILE_WRITE|NETWORK|SHELL|ENV_READ|PROCESS"
    )
    path: str | None = None
    network_target: str | None = None
    env_key: str | None = None


@router.get("/profiles")
def list_profiles(
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal)
    items = svc.list_profiles(status=status, limit=limit, offset=offset)
    return {"items": items, "limit": limit, "offset": offset}


@router.post("/profiles")
def create_profile(
    payload: ProfileCreate,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal, write=True)
    try:
        return svc.create_profile(created_by=_actor(principal), **payload.model_dump())
    except SandboxError as exc:
        raise _handle(exc) from exc


@router.get("/profiles/{profile_id}")
def get_profile(
    profile_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal)
    try:
        return svc.get_profile(profile_id)
    except SandboxError as exc:
        raise _handle(exc) from exc


@router.get("/sessions")
def list_sessions(
    runtime_identity_id: UUID | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal)
    items = svc.list_sessions(
        runtime_identity_id=runtime_identity_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.post("/sessions")
def open_session(
    payload: SessionOpen,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal, write=True)
    try:
        return svc.open_session(created_by=_actor(principal), **payload.model_dump())
    except SandboxError as exc:
        raise _handle(exc) from exc


@router.get("/sessions/{session_id}")
def get_session(
    session_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal)
    try:
        return svc.get_session(session_id)
    except SandboxError as exc:
        raise _handle(exc) from exc


@router.post("/sessions/{session_id}/close")
def close_session(
    session_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal, write=True)
    try:
        return svc.close_session(session_id)
    except SandboxError as exc:
        raise _handle(exc) from exc


@router.post("/peer-verify")
def peer_verify(
    payload: PeerVerifyRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal, write=True)
    try:
        return svc.verify_peer(created_by=_actor(principal), **payload.model_dump())
    except SandboxError as exc:
        raise _handle(exc) from exc


@router.get("/peer-receipts")
def list_peer_receipts(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal)
    items = svc.list_peer_receipts(limit=limit, offset=offset)
    return {"items": items, "limit": limit, "offset": offset}


@router.post("/authorize")
def authorize_action(
    payload: AuthorizeRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_user),
    svc: RuntimeSandboxService = Depends(_svc),
):
    _authorize(db, principal, write=True)
    try:
        return svc.authorize_action(**payload.model_dump())
    except SandboxError as exc:
        raise _handle(exc) from exc
