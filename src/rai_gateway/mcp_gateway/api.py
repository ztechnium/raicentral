"""HTTP API for the governed MCP gateway (RAI-WP24)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import (
    TenantContext,
    require_permission,
    require_runtime_credential,
    require_runtime_or_permission,
)
from rai_gateway.core.database import get_db
from rai_gateway.core.deferred import evidence_writer
from rai_gateway.mcp_gateway.domain import McpGatewayError, McpToolCallRequest
from rai_gateway.mcp_gateway.service import McpGatewayService
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService

router = APIRouter(prefix="/v1/mcp-gateway", tags=["mcp-gateway"])


class ToolCallBody(BaseModel):
    tool_id: UUID | None = None
    tool_key: str | None = None
    arguments: dict[str, Any] | None = None
    delegation_id: UUID | None = None
    correlation_id: str | None = None
    trace_id: str | None = None
    idempotency_key: str | None = None
    apply_guardrails: bool = False
    execute: bool = True


def _http_error(exc: McpGatewayError) -> HTTPException:
    status = 400
    if exc.code in {"SERVER_NOT_FOUND", "TOOL_NOT_FOUND"}:
        status = 404
    elif exc.code in {"IDENTITY_DENIED", "SECURITY_DENIED", "GUARDRAIL_DENIED"}:
        status = 403
    return HTTPException(status_code=status, detail=exc.to_dict())


@router.get("/servers/{mcp_server_id}/tools")
def list_mcp_gateway_tools(
    mcp_server_id: UUID,
    _caller: None = Depends(require_runtime_or_permission("registry:read")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        tools = McpGatewayService(db).list_tools(mcp_server_id)
    except McpGatewayError as exc:
        raise _http_error(exc) from exc
    return {"mcp_server_id": str(mcp_server_id), "tools": [t.to_dict() for t in tools]}


@router.post("/servers/{mcp_server_id}/discover")
def discover_mcp_gateway_tools(
    mcp_server_id: UUID,
    # Writes discovered tools to the registry, like /registry/.../sync-tools.
    _tenant: TenantContext = Depends(require_permission("registry:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        result = McpGatewayService(db).discover(mcp_server_id)
    except McpGatewayError as exc:
        raise _http_error(exc) from exc
    return result.to_dict()


@router.post("/servers/{mcp_server_id}/tools/call")
def call_mcp_gateway_tool(
    mcp_server_id: UUID,
    body: ToolCallBody,
    # Checked before the server, tool and arguments, whose errors describe the catalog.
    credential: str = Depends(require_runtime_credential),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if body.tool_id is None and not body.tool_key:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "TOOL_REQUIRED",
                "message": "tool_id or tool_key is required",
            },
        )
    try:
        result = McpGatewayService(
            db, enforcement=RuntimeEnforcementService(db, deferred=evidence_writer())
        ).call_tool(
            McpToolCallRequest(
                mcp_server_id=mcp_server_id,
                tool_id=body.tool_id,
                tool_key=body.tool_key,
                arguments=body.arguments,
                credential_secret=credential,
                delegation_id=body.delegation_id,
                correlation_id=body.correlation_id,
                trace_id=body.trace_id,
                idempotency_key=body.idempotency_key,
                apply_guardrails=body.apply_guardrails,
                execute=body.execute,
            )
        )
    except McpGatewayError as exc:
        raise _http_error(exc) from exc
    return result.to_dict()
