"""Domain types for the governed MCP gateway (RAI-WP24)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID


class McpGatewayErrorCode(StrEnum):
    SERVER_NOT_FOUND = "SERVER_NOT_FOUND"
    SERVER_INACTIVE = "SERVER_INACTIVE"
    TOOL_NOT_FOUND = "TOOL_NOT_FOUND"
    TOOL_NOT_ACTIVE = "TOOL_NOT_ACTIVE"
    TOOL_SERVER_MISMATCH = "TOOL_SERVER_MISMATCH"
    SECURITY_DENIED = "SECURITY_DENIED"
    GUARDRAIL_DENIED = "GUARDRAIL_DENIED"
    IDENTITY_DENIED = "IDENTITY_DENIED"
    DISCOVERY_FAILED = "DISCOVERY_FAILED"
    EXECUTION_FAILED = "EXECUTION_FAILED"


@dataclass
class McpGatewayError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.code}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


@dataclass
class ToolCatalogEntry:
    tool_id: str
    tool_key: str
    name: str
    status: str
    description: str | None = None
    input_schema: dict[str, Any] | None = None
    security: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_id": self.tool_id,
            "tool_key": self.tool_key,
            "name": self.name,
            "status": self.status,
            "description": self.description,
            "input_schema": self.input_schema,
            "security": self.security,
        }


@dataclass
class GovernedDiscoveryResult:
    mcp_server_id: str
    client_tools: list[ToolCatalogEntry] = field(default_factory=list)
    discovered: list[str] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)
    denied_advertisements: list[dict[str, Any]] = field(default_factory=list)
    review_advertisements: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mcp_server_id": self.mcp_server_id,
            "client_tools": [t.to_dict() for t in self.client_tools],
            "discovered": list(self.discovered),
            "matched": list(self.matched),
            "denied_advertisements": list(self.denied_advertisements),
            "review_advertisements": list(self.review_advertisements),
        }


@dataclass
class McpToolCallRequest:
    mcp_server_id: UUID
    tool_id: UUID | None = None
    tool_key: str | None = None
    arguments: dict[str, Any] | None = None
    credential_secret: str = ""
    delegation_id: UUID | None = None
    correlation_id: str | None = None
    trace_id: str | None = None
    idempotency_key: str | None = None
    apply_guardrails: bool = False
    execute: bool = True


@dataclass
class McpToolCallResult:
    allowed: bool
    decision: str
    reason_codes: list[str] = field(default_factory=list)
    receipt_id: UUID | None = None
    execution_source: str | None = None
    security: dict[str, Any] | None = None
    result_payload: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "decision": self.decision,
            "reason_codes": list(self.reason_codes),
            "receipt_id": str(self.receipt_id) if self.receipt_id else None,
            "execution_source": self.execution_source,
            "security": self.security,
            "result_payload": self.result_payload,
            "error": self.error,
        }
