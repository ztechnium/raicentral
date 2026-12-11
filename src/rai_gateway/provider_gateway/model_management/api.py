"""HTTP API for cross-provider model management (RAI-WP18)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.database import get_db
from rai_gateway.provider_gateway.model_management.service import ModelManagementService

router = APIRouter(prefix="/v1/providers/catalog", tags=["provider-model-catalog"])


class ResidencyUpdate(BaseModel):
    region: str | None = Field(default=None, max_length=64)
    data_residency: str | None = Field(default=None, max_length=64)


class AllowlistEvaluateRequest(BaseModel):
    provider: str
    model_name: str
    runtime_identity_id: UUID | None = None
    required_residency: str | None = None


@router.get("/providers")
def list_providers(db: Session = Depends(get_db)) -> dict[str, Any]:
    items = ModelManagementService(db).list_providers()
    return {"providers": [p.to_dict() for p in items]}


@router.get("/models")
def list_models(
    provider: str | None = Query(default=None),
    status: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    items = ModelManagementService(db).list_models(provider=provider, status=status)
    return {"models": [m.to_dict() for m in items]}


@router.patch("/models/{model_id}/residency")
def update_residency(
    model_id: UUID,
    body: ResidencyUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        entry = ModelManagementService(db).update_residency(
            model_id,
            region=body.region,
            data_residency=body.data_residency,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return entry.to_dict()


@router.post("/allowlist/evaluate")
def evaluate_allowlist(
    body: AllowlistEvaluateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    decision = ModelManagementService(db).evaluate_allowlist(
        provider=body.provider,
        model_name=body.model_name,
        runtime_identity_id=body.runtime_identity_id,
        required_residency=body.required_residency,
    )
    return decision.to_dict()


@router.post("/providers/{provider}/health")
def check_provider_health(
    provider: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    report = ModelManagementService(db).check_provider_health(provider)
    return report.to_dict()
