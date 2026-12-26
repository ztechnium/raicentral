"""Governed MCP tool-call proxy (RAI-WP24)."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.mcp_gateway.domain import (
    McpGatewayError,
    McpGatewayErrorCode,
    McpToolCallRequest,
    McpToolCallResult,
)
from rai_gateway.mcp_security.domain import McpSecurityDecision
from rai_gateway.mcp_security.service import McpSecurityService
from rai_gateway.models.registry import MCPServer, ToolResource
from rai_gateway.runtime_enforcement.domain import ExecutionSource
from rai_gateway.runtime_enforcement.gateway import RuntimeGateway
from rai_gateway.runtime_enforcement.gateway_action import (
    GatewayAction,
    GatewayActionType,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService


def _args_digest(arguments: dict[str, Any] | None) -> str:
    canonical = json.dumps(
        arguments or {}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class McpGatewayProxy:
    """Identity + WP15 + RuntimeGateway path for MCP tool calls."""

    def __init__(
        self,
        db: Session,
        *,
        gateway: RuntimeGateway | None = None,
        security: McpSecurityService | None = None,
        enforcement: RuntimeEnforcementService | None = None,
    ) -> None:
        self._db = db
        self._security = security or McpSecurityService()
        if gateway is not None:
            self._gateway = gateway
        else:
            self._gateway = RuntimeGateway(
                db, enforcement=enforcement or RuntimeEnforcementService(db)
            )

    def _resolve_server(self, mcp_server_id: UUID) -> MCPServer:
        mcp = self._db.query(MCPServer).filter(MCPServer.id == mcp_server_id).first()
        if mcp is None:
            raise McpGatewayError(
                McpGatewayErrorCode.SERVER_NOT_FOUND.value,
                f"MCP server not found: {mcp_server_id}",
            )
        if (mcp.status or "").upper() != "ACTIVE":
            raise McpGatewayError(
                McpGatewayErrorCode.SERVER_INACTIVE.value,
                f"MCP server is {(mcp.status or 'UNKNOWN').upper()}",
            )
        return mcp

    def _resolve_tool(
        self, mcp: MCPServer, *, tool_id: UUID | None, tool_key: str | None
    ) -> ToolResource:
        tool: ToolResource | None = None
        if tool_id is not None:
            tool = (
                self._db.query(ToolResource).filter(ToolResource.id == tool_id).first()
            )
        elif tool_key:
            tool = (
                self._db.query(ToolResource)
                .filter(
                    ToolResource.mcp_server_id == mcp.id,
                    ToolResource.tool_key == tool_key,
                )
                .first()
            )
        if tool is None:
            raise McpGatewayError(
                McpGatewayErrorCode.TOOL_NOT_FOUND.value,
                "Tool not found in registry",
            )
        if tool.mcp_server_id != mcp.id:
            raise McpGatewayError(
                McpGatewayErrorCode.TOOL_SERVER_MISMATCH.value,
                "Tool does not belong to the requested MCP server",
                details={
                    "tool_id": str(tool.id),
                    "mcp_server_id": str(mcp.id),
                    "tool_mcp_server_id": str(tool.mcp_server_id)
                    if tool.mcp_server_id
                    else None,
                },
            )
        if (tool.status or "").upper() != "ACTIVE":
            raise McpGatewayError(
                McpGatewayErrorCode.TOOL_NOT_ACTIVE.value,
                f"Tool status is {(tool.status or 'UNKNOWN').upper()}; not callable",
                details={"tool_id": str(tool.id), "status": tool.status},
            )
        return tool

    def call(self, request: McpToolCallRequest) -> McpToolCallResult:
        mcp = self._resolve_server(request.mcp_server_id)
        tool = self._resolve_tool(
            mcp, tool_id=request.tool_id, tool_key=request.tool_key
        )
        meta = tool.metadata_ if isinstance(tool.metadata_, dict) else {}
        input_schema = meta.get("input_schema")
        if not isinstance(input_schema, dict):
            input_schema = None

        trusted = [
            t.tool_key
            for t in self._db.query(ToolResource)
            .filter(
                ToolResource.mcp_server_id == mcp.id,
                ToolResource.status == "ACTIVE",
            )
            .all()
        ]
        security = self._security.evaluate_invocation(
            tool_name=tool.tool_key,
            arguments=request.arguments or {},
            input_schema=input_schema,
            trusted_tool_names=trusted,
        )
        if security.decision == McpSecurityDecision.DENY.value:
            return McpToolCallResult(
                allowed=False,
                decision="DENY",
                reason_codes=["MCP_SECURITY_DENIED"],
                security=security.to_dict(),
                error=McpGatewayError(
                    McpGatewayErrorCode.SECURITY_DENIED.value,
                    "Tool call denied by MCP security evaluation",
                    details=security.to_dict(),
                ).to_dict(),
            )

        if request.apply_guardrails:
            from rai_gateway.guardrails import (
                GuardrailDecision,
                GuardrailRequest,
                GuardrailService,
            )

            gr = GuardrailService().evaluate(
                GuardrailRequest(
                    surface="TOOL",
                    content=request.arguments or {},
                    json_schema=input_schema,
                )
            )
            if gr.decision == GuardrailDecision.DENY.value:
                return McpToolCallResult(
                    allowed=False,
                    decision="DENY",
                    reason_codes=["MCP_GUARDRAIL_DENIED", *gr.reason_codes],
                    security=security.to_dict(),
                    error=McpGatewayError(
                        McpGatewayErrorCode.GUARDRAIL_DENIED.value,
                        "Tool call denied by programmable guardrails",
                        details=gr.to_dict(),
                    ).to_dict(),
                )

        action = GatewayAction(
            action_type=GatewayActionType.MCP_TOOL_CALL.value,
            integration_type="mcp",
            integration_id=mcp.id,
            tool_id=tool.id,
            parameters={
                # Governance-safe summary only — raw args stay off the action.
                "tool_key": tool.tool_key,
                "argument_keys": sorted((request.arguments or {}).keys()),
            },
            input_metadata={
                "arguments_sha256": _args_digest(request.arguments),
                "argument_count": len(request.arguments or {}),
            },
            delegation_id=request.delegation_id,
            correlation_id=request.correlation_id,
            trace_id=request.trace_id,
            idempotency_key=request.idempotency_key,
            declared_tools=[tool.tool_key],
            execution_source=ExecutionSource.MCP_PROXY.value,
            guardrail_content=request.arguments or {},
        )

        if not request.credential_secret:
            return McpToolCallResult(
                allowed=False,
                decision="DENY",
                reason_codes=["RUNTIME_AUTHENTICATION_FAILED"],
                security=security.to_dict(),
                error=McpGatewayError(
                    McpGatewayErrorCode.IDENTITY_DENIED.value,
                    "Runtime credential required for MCP gateway calls",
                ).to_dict(),
            )

        if request.execute:
            decision = self._gateway.execute_authorized_gateway_action(
                action, credential_secret=request.credential_secret
            )
        else:
            decision = self._gateway.authorize_gateway_action(
                action, credential_secret=request.credential_secret
            )

        if not decision.allowed:
            return McpToolCallResult(
                allowed=False,
                decision=decision.decision,
                reason_codes=list(decision.reason_codes),
                receipt_id=decision.receipt_id,
                execution_source=decision.execution_source,
                security=security.to_dict(),
                error=McpGatewayError(
                    McpGatewayErrorCode.GUARDRAIL_DENIED.value
                    if any(c.startswith("GUARDRAIL_") for c in decision.reason_codes)
                    else McpGatewayErrorCode.IDENTITY_DENIED.value
                    if any(
                        "AUTH" in c or "IDENTITY" in c for c in decision.reason_codes
                    )
                    else McpGatewayErrorCode.EXECUTION_FAILED.value,
                    "MCP gateway call denied by runtime enforcement",
                    details={"reason_codes": list(decision.reason_codes)},
                ).to_dict(),
            )

        return McpToolCallResult(
            allowed=True,
            decision=decision.decision,
            reason_codes=list(decision.reason_codes),
            receipt_id=decision.receipt_id,
            execution_source=decision.execution_source
            or ExecutionSource.MCP_PROXY.value,
            security=security.to_dict(),
            result_payload={
                "execution_attempted": bool(decision.execution_attempted),
                "tool_key": tool.tool_key,
            },
        )
