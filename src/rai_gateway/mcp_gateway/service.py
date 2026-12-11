"""McpGatewayService façade (RAI-WP24)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.mcp_gateway.discovery import GovernedMcpDiscovery
from rai_gateway.mcp_gateway.domain import (
    GovernedDiscoveryResult,
    McpToolCallRequest,
    McpToolCallResult,
    ToolCatalogEntry,
)
from rai_gateway.mcp_gateway.proxy import McpGatewayProxy
from rai_gateway.mcp_security.service import McpSecurityService
from rai_gateway.registry.mcp_discovery import MCPToolDiscoveryClient
from rai_gateway.runtime_enforcement.gateway import RuntimeGateway
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService


class McpGatewayService:
    """Governed discovery + tool calls with identity and receipts."""

    def __init__(
        self,
        db: Session,
        *,
        discovery_client: MCPToolDiscoveryClient | None = None,
        gateway: RuntimeGateway | None = None,
        enforcement: RuntimeEnforcementService | None = None,
        security: McpSecurityService | None = None,
    ) -> None:
        security = security or McpSecurityService()
        self._discovery = GovernedMcpDiscovery(
            db, discovery_client=discovery_client, security=security
        )
        self._proxy = McpGatewayProxy(
            db, gateway=gateway, security=security, enforcement=enforcement
        )

    def discover(self, mcp_server_id: UUID) -> GovernedDiscoveryResult:
        return self._discovery.discover_and_sync(mcp_server_id)

    def list_tools(self, mcp_server_id: UUID) -> list[ToolCatalogEntry]:
        return self._discovery.list_client_tools(mcp_server_id)

    def call_tool(self, request: McpToolCallRequest) -> McpToolCallResult:
        return self._proxy.call(request)
