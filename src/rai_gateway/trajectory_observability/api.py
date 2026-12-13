"""HTTP API for trajectory / session observability (RAI-WP28)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.evidence.content_access import (
    CONTENT_EXPORT_PERMISSION,
    CONTENT_READ_PERMISSION,
)
from rai_gateway.trajectory_observability.domain import CorrelationQuery
from rai_gateway.trajectory_observability.service import TrajectoryObservabilityService

router = APIRouter(prefix="/v1/observability", tags=["observability"])


@router.get("/sessions/resolve")
def resolve_session_correlation(
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:read")),
    otel_trace_id: str | None = Query(default=None),
    correlation_id: str | None = Query(default=None),
    client_session_id: str | None = Query(default=None),
    session_key: str | None = Query(default=None),
    trajectory_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    svc = TrajectoryObservabilityService(db)
    try:
        return svc.resolve(
            CorrelationQuery(
                otel_trace_id=otel_trace_id,
                correlation_id=correlation_id,
                client_session_id=client_session_id,
                session_key=session_key,
                trajectory_id=trajectory_id,
            ),
            limit=limit,
        )
    except RaiException as exc:
        if exc.error_code == ErrorCode.INVALID_REQUEST:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        raise


@router.get("/search")
def observability_search(
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:read")),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    otel_trace_id: str | None = Query(default=None),
    correlation_id: str | None = Query(default=None),
    trajectory_id: UUID | None = Query(default=None),
    conversation_id: str | None = Query(default=None),
    entity_types: str | None = Query(default=None),
    content_search: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
):
    if content_search and content_search.strip():
        if not tenant.has_permission(CONTENT_READ_PERMISSION):
            raise HTTPException(
                status_code=403,
                detail="content_search requires evidence:content:read",
            )
    parsed_types: tuple[str, ...] = ("ENFORCEMENT", "EXECUTION", "EVIDENCE_EVENT")
    if entity_types:
        parsed_types = tuple(
            part.strip().upper() for part in entity_types.split(",") if part.strip()
        )
        allowed = {"ENFORCEMENT", "EXECUTION", "EVIDENCE_EVENT"}
        if not parsed_types or any(t not in allowed for t in parsed_types):
            raise HTTPException(
                status_code=400,
                detail="entity_types must be ENFORCEMENT, EXECUTION, and/or EVIDENCE_EVENT",
            )
    svc = TrajectoryObservabilityService(db)
    try:
        return svc.search(
            date_from=date_from,
            date_to=date_to,
            otel_trace_id=otel_trace_id,
            correlation_id=correlation_id,
            trajectory_id=trajectory_id,
            conversation_id=conversation_id,
            entity_types=parsed_types,
            cursor=cursor,
            limit=limit,
            content_search=content_search.strip() if content_search else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/trajectories/{trajectory_id}/export")
def export_observability_trajectory(
    trajectory_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:export")),
    redaction_mode: str | None = Query(default="SECRETS_ONLY"),
):
    svc = TrajectoryObservabilityService(db)
    content_allowed = tenant.has_permission(CONTENT_EXPORT_PERMISSION)
    try:
        return svc.export_trajectory(
            trajectory_id,
            content_export_allowed=content_allowed,
            redaction_mode=redaction_mode,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Trajectory not found") from exc
