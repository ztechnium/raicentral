"""HTTP API for prompt capture and version attribution (RAI-WP29)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.evidence.content_access import (
    CONTENT_READ_PERMISSION,
    strip_observed_prompt_content,
)
from rai_gateway.evidence.service import TrajectoryService
from rai_gateway.prompt_capture.retention import PromptCaptureRetentionError
from rai_gateway.prompt_capture.service import PromptCaptureService

router = APIRouter(prefix="/v1/prompt-capture", tags=["prompt-capture"])


@router.get("/records")
def list_prompt_capture_records(
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:read")),
    trajectory_id: UUID | None = Query(default=None),
    agent_version_id: UUID | None = Query(default=None),
    prompt_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    svc = PromptCaptureService(db)
    rows = svc.list_records(
        trajectory_id=trajectory_id,
        agent_version_id=agent_version_id,
        prompt_id=prompt_id,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [svc.serialize(row) for row in rows],
        "limit": limit,
        "offset": offset,
        "count": len(rows),
    }


@router.get("/records/{record_id}")
def get_prompt_capture_record(
    record_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:read")),
):
    svc = PromptCaptureService(db)
    row = svc.get_by_id(record_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Prompt capture record not found")
    return svc.serialize(row)


@router.get("/events/{event_id}/attribution")
def get_event_version_attribution(
    event_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:read")),
):
    svc = PromptCaptureService(db)
    attribution = svc.attribution_for_event(event_id)
    if attribution is None:
        # Fall back to observed-prompt metadata without inventing catalog links.
        traj_svc = TrajectoryService(db)
        detail = traj_svc.get_observed_prompt(event_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Observed prompt not found")
        if not tenant.has_permission(CONTENT_READ_PERMISSION):
            detail = strip_observed_prompt_content(detail)
        return {
            "capture_record_id": None,
            "agent_id": detail.get("agent_id"),
            "agent_version_id": detail.get("agent_version_id"),
            "prompt_id": detail.get("prompt_id"),
            "prompt_version": detail.get("prompt_version"),
            "attribution_method": detail.get("attribution_method") or "NONE",
            "template_fingerprint": detail.get("template_fingerprint"),
            "content_purged": False,
            "retention_days": None,
            "observed_prompt": detail,
        }
    return attribution


@router.get("/retention/eligible")
def list_purge_eligible_captures(
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:manage")),
    limit: int = Query(default=100, ge=1, le=500),
):
    svc = PromptCaptureService(db)
    return {"items": svc.list_purge_eligible(limit=limit), "limit": limit}


@router.post("/records/{record_id}/purge-content")
def purge_prompt_capture_content(
    record_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("evidence:manage")),
):
    svc = PromptCaptureService(db)
    actor = (
        getattr(tenant, "user_id", None) or getattr(tenant, "subject", None) or "api"
    )
    try:
        result = svc.purge_content(record_id, actor=str(actor))
    except PromptCaptureRetentionError as exc:
        status = 404 if exc.code == "NOT_FOUND" else 409
        raise HTTPException(status_code=status, detail=exc.message) from exc
    db.commit()
    return result
