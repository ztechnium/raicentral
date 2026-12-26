"""HTTP API for programmable guardrails (RAI-WP23)."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import (
    TenantContext,
    require_permission,
    require_runtime_or_permission,
)
from rai_gateway.core.database import get_db
from rai_gateway.guardrails.configuration import (
    GuardrailConfigError,
    GuardrailConfigurationService,
)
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
def list_providers(
    _caller: None = Depends(require_runtime_or_permission("policies:read")),
) -> dict[str, Any]:
    return {"providers": describe_providers()}


@router.post("/evaluate")
def evaluate_guardrails(
    body: GuardrailEvaluateBody,
    _caller: None = Depends(require_runtime_or_permission("policies:read")),
) -> dict[str, Any]:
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


# --- configurable templates -------------------------------------------------


class GuardrailSettingsBody(BaseModel):
    """Omitted settings use the template default."""

    action: Literal["MASK", "BLOCK"] | None = None
    surfaces: list[str] | None = None
    detectors: list[str] | None = None
    mask_style: Literal["LABEL", "LAST4"] | None = None
    terms: list[str] | None = None
    allow_terms: list[str] | None = None
    max_chars: int | None = None


class GuardrailConfigurationBody(BaseModel):
    mode: Literal["OFF", "OBSERVE", "ENFORCE"]
    ai_system_id: UUID | None = None
    settings: GuardrailSettingsBody = Field(default_factory=GuardrailSettingsBody)
    reason: str | None = Field(default=None, max_length=500)


class GuardrailTestBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=20_000)
    surface: Literal["INPUT", "OUTPUT", "TOOL_CALL", "TOOL_RESULT"] = "INPUT"
    ai_system_id: UUID | None = None
    template_key: str | None = None
    settings: GuardrailSettingsBody = Field(default_factory=GuardrailSettingsBody)


def _config_error(exc: GuardrailConfigError) -> HTTPException:
    return HTTPException(
        status_code=exc.status, detail={"code": exc.code, "message": exc.message}
    )


def _role(tenant: TenantContext) -> str:
    return ",".join(sorted(tenant.roles)) or "admin"


@router.get("/templates")
def list_templates(
    ai_system_id: UUID | None = None,
    tenant: TenantContext = Depends(require_permission("policies:read")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Every built-in template with its effective configuration (OFF by default)."""
    try:
        items = GuardrailConfigurationService(db).catalog(ai_system_id)
    except GuardrailConfigError as exc:
        raise _config_error(exc) from exc
    return {"items": items}


@router.put("/templates/{template_key}/configuration")
def save_configuration(
    template_key: str,
    body: GuardrailConfigurationBody,
    tenant: TenantContext = Depends(require_permission("policies:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return GuardrailConfigurationService(db).save(
            template_key,
            mode=body.mode,
            overrides=body.settings.model_dump(),
            ai_system_id=body.ai_system_id,
            actor=tenant.user_id,
            actor_role=_role(tenant),
            reason=body.reason,
        )
    except GuardrailConfigError as exc:
        raise _config_error(exc) from exc


@router.delete("/templates/{template_key}/configuration")
def reset_configuration(
    template_key: str,
    ai_system_id: UUID | None = None,
    tenant: TenantContext = Depends(require_permission("policies:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return GuardrailConfigurationService(db).reset(
            template_key,
            ai_system_id=ai_system_id,
            actor=tenant.user_id,
            actor_role=_role(tenant),
        )
    except GuardrailConfigError as exc:
        raise _config_error(exc) from exc


@router.post("/test")
def test_guardrails(
    body: GuardrailTestBody,
    tenant: TenantContext = Depends(require_permission("policies:read")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Dry run against sample text. Nothing is stored."""
    try:
        return GuardrailConfigurationService(db).preview(
            body.text,
            body.surface,
            ai_system_id=body.ai_system_id,
            template_key=body.template_key,
            overrides=body.settings.model_dump(),
        )
    except GuardrailConfigError as exc:
        raise _config_error(exc) from exc
