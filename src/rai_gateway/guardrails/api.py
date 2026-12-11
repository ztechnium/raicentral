"""HTTP API for programmable guardrails (RAI-WP23)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from rai_gateway.guardrails.domain import GuardrailRequest, GuardrailSurface
from rai_gateway.guardrails.registry import describe_providers
from rai_gateway.guardrails.service import GuardrailService

router = APIRouter(prefix="/v1/guardrails", tags=["guardrails"])


class GuardrailEvaluateBody(BaseModel):
    surface: str = Field(..., description="INPUT | OUTPUT | TOOL | RAG")
    content: Any = None
    categories: list[str] | None = None
    providers: list[str] | None = None
    json_schema: dict[str, Any] | None = None
    rag_context: str | list[str] | None = None
    fail_closed: bool = True
    metadata: dict[str, Any] | None = None


@router.get("/providers")
def list_providers() -> dict[str, Any]:
    return {"providers": describe_providers()}


@router.post("/evaluate")
def evaluate_guardrails(body: GuardrailEvaluateBody) -> dict[str, Any]:
    surface = (body.surface or "").upper()
    if surface not in {s.value for s in GuardrailSurface}:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_SURFACE",
                "message": f"surface must be one of {[s.value for s in GuardrailSurface]}",
            },
        )
    result = GuardrailService().evaluate(
        GuardrailRequest(
            surface=surface,
            content=body.content,
            categories=body.categories,
            providers=body.providers,
            json_schema=body.json_schema,
            rag_context=body.rag_context,
            fail_closed=body.fail_closed,
            metadata=dict(body.metadata or {}),
        )
    )
    return result.to_dict()
