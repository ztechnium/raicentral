"""HTTP API for gateway response cache controls (RAI-WP21)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.database import get_db
from rai_gateway.provider_gateway.caching.service import CacheError, GatewayCacheService

router = APIRouter(prefix="/v1/providers/cache", tags=["provider-cache"])


class CachePolicyUpdate(BaseModel):
    tenant_id: UUID | None = None
    exact_enabled: bool | None = None
    semantic_enabled: bool | None = None
    ttl_seconds: int | None = Field(default=None, ge=1, le=86400)
    semantic_threshold: float | None = Field(default=None, ge=0.5, le=1.0)
    max_entries: int | None = Field(default=None, ge=1, le=100000)
    metadata: dict[str, Any] | None = None


class CacheInvalidate(BaseModel):
    tenant_id: UUID | None = None
    global_epoch: bool = False


def _http_error(exc: CacheError) -> HTTPException:
    status = 400
    if exc.code in {"TENANT_REQUIRED", "DB_REQUIRED"}:
        status = 400
    return HTTPException(
        status_code=status, detail={"code": exc.code, "message": exc.message}
    )


@router.get("/stats")
def cache_stats(db: Session = Depends(get_db)) -> dict[str, Any]:
    return GatewayCacheService(db).stats().to_dict()


@router.get("/policy")
def get_cache_policy(
    tenant_id: UUID | None = None, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        return GatewayCacheService(db).get_policy(tenant_id).to_dict()
    except CacheError as exc:
        raise _http_error(exc) from exc


@router.put("/policy")
def put_cache_policy(
    body: CachePolicyUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        view = GatewayCacheService(db).upsert_policy(
            tenant_id=body.tenant_id,
            exact_enabled=body.exact_enabled,
            semantic_enabled=body.semantic_enabled,
            ttl_seconds=body.ttl_seconds,
            semantic_threshold=body.semantic_threshold,
            max_entries=body.max_entries,
            metadata=body.metadata,
        )
        return view.to_dict()
    except CacheError as exc:
        raise _http_error(exc) from exc


@router.post("/invalidate")
def invalidate_cache(
    body: CacheInvalidate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        return GatewayCacheService(db).invalidate(
            tenant_id=body.tenant_id, global_epoch=body.global_epoch
        )
    except CacheError as exc:
        raise _http_error(exc) from exc
