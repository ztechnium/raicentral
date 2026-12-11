"""HTTP API for gateway routing profiles (RAI-WP19)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.database import get_db
from rai_gateway.provider_gateway.routing.service import RoutingError, RoutingService

router = APIRouter(prefix="/v1/providers/routing", tags=["provider-routing"])


class CandidateIn(BaseModel):
    provider: str
    model_name: str
    weight: int = Field(default=1, ge=1)
    priority: int = Field(default=100)
    enabled: bool = True


class RouteCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    strategy: str = Field(default="PRIORITY")
    candidates: list[CandidateIn]
    required_residency: str | None = None
    circuit_failure_threshold: int = Field(default=3, ge=1)
    circuit_recovery_seconds: int = Field(default=30, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    status: str = "ACTIVE"


class RouteUpdate(BaseModel):
    strategy: str | None = None
    candidates: list[CandidateIn] | None = None
    required_residency: str | None = None
    clear_residency: bool = False
    circuit_failure_threshold: int | None = Field(default=None, ge=1)
    circuit_recovery_seconds: int | None = Field(default=None, ge=1)
    status: str | None = None
    metadata: dict[str, Any] | None = None


class RouteEvaluate(BaseModel):
    route_name: str
    runtime_identity_id: UUID | None = None
    required_residency: str | None = None


def _http_error(exc: RoutingError) -> HTTPException:
    status = 404 if exc.code in {"ROUTE_NOT_FOUND"} else 400
    if exc.code == "ROUTE_EXISTS":
        status = 409
    return HTTPException(
        status_code=status, detail={"code": exc.code, "message": exc.message}
    )


@router.get("/profiles")
def list_profiles(db: Session = Depends(get_db)) -> dict[str, Any]:
    items = RoutingService(db).list_profiles()
    return {"profiles": [p.to_dict() for p in items]}


@router.post("/profiles", status_code=201)
def create_profile(body: RouteCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        profile = RoutingService(db).create_profile(
            name=body.name,
            strategy=body.strategy,
            candidates=[c.model_dump() for c in body.candidates],
            required_residency=body.required_residency,
            circuit_failure_threshold=body.circuit_failure_threshold,
            circuit_recovery_seconds=body.circuit_recovery_seconds,
            metadata=body.metadata,
            status=body.status,
        )
    except RoutingError as exc:
        raise _http_error(exc) from exc
    return profile.to_dict()


@router.get("/profiles/{name}")
def get_profile(name: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return RoutingService(db).get_profile(name).to_dict()
    except RoutingError as exc:
        raise _http_error(exc) from exc


@router.patch("/profiles/{name}")
def update_profile(
    name: str, body: RouteUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        profile = RoutingService(db).update_profile(
            name,
            strategy=body.strategy,
            candidates=(
                [c.model_dump() for c in body.candidates]
                if body.candidates is not None
                else None
            ),
            required_residency=body.required_residency,
            clear_residency=body.clear_residency,
            circuit_failure_threshold=body.circuit_failure_threshold,
            circuit_recovery_seconds=body.circuit_recovery_seconds,
            status=body.status,
            metadata=body.metadata,
        )
    except RoutingError as exc:
        raise _http_error(exc) from exc
    return profile.to_dict()


@router.post("/evaluate")
def evaluate_route(
    body: RouteEvaluate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        result = RoutingService(db).select(
            body.route_name,
            runtime_identity_id=body.runtime_identity_id,
            required_residency=body.required_residency,
        )
    except RoutingError as exc:
        raise _http_error(exc) from exc
    return result.to_dict()


@router.get("/circuits")
def circuit_snapshot(db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"circuits": RoutingService(db).circuit_snapshot()}
