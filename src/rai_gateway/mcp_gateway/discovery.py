"""Governed MCP tool discovery (RAI-WP24)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.mcp_gateway.domain import (
    GovernedDiscoveryResult,
    McpGatewayError,
    McpGatewayErrorCode,
    ToolCatalogEntry,
)
from rai_gateway.mcp_security.domain import McpSecurityDecision
from rai_gateway.mcp_security.service import McpSecurityService
from rai_gateway.models.registry import MCPServer, ToolResource
from rai_gateway.registry.mcp_discovery import (
    DiscoveredTool,
    MCPDiscoveryService,
    MCPToolDiscoveryClient,
)


class GovernedMcpDiscovery:
    """Sync/list MCP tools with WP15 advertisement evaluation.

    Unknown tools remain DISCOVERED (never auto-activated). Client-visible
    catalog returns ACTIVE tools that pass security evaluation only.
    """

    def __init__(
        self,
        db: Session,
        *,
        discovery_client: MCPToolDiscoveryClient | None = None,
        security: McpSecurityService | None = None,
    ) -> None:
        self._db = db
        self._discovery = MCPDiscoveryService(db, discovery_client=discovery_client)
        self._security = security or McpSecurityService()

    def _server(self, mcp_server_id: UUID) -> MCPServer:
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
                details={"mcp_server_id": str(mcp_server_id)},
            )
        return mcp

    def _trusted_names(self, mcp: MCPServer) -> list[str]:
        tools = (
            self._db.query(ToolResource)
            .filter(
                ToolResource.mcp_server_id == mcp.id,
                ToolResource.status == "ACTIVE",
            )
            .all()
        )
        names: list[str] = []
        for tool in tools:
            names.append(tool.tool_key)
            names.append(tool.name)
            meta = tool.metadata_ if isinstance(tool.metadata_, dict) else {}
            native = meta.get("native_name")
            if isinstance(native, str) and native.strip():
                names.append(native)
        return names

    def _evaluate_ad(
        self,
        *,
        tool_name: str,
        description: str | None,
        input_schema: dict | None,
        mcp: MCPServer,
    ):
        trusted = self._trusted_names(mcp)
        # Prefer pinned baseline from matching ACTIVE catalog row when present.
        pinned_schema = None
        pinned_fp = None
        for tool in (
            self._db.query(ToolResource)
            .filter(ToolResource.mcp_server_id == mcp.id)
            .all()
        ):
            meta = tool.metadata_ if isinstance(tool.metadata_, dict) else {}
            native = str(meta.get("native_name") or tool.name).strip().lower()
            if native == tool_name.strip().lower() or tool.tool_key.lower().endswith(
                f".{tool_name.strip().lower()}"
            ):
                pinned_schema = meta.get("pinned_input_schema") or meta.get(
                    "input_schema"
                )
                pinned_fp = meta.get("schema_fingerprint")
                if isinstance(pinned_schema, dict) or pinned_fp:
                    break
                pinned_schema = None
                pinned_fp = None
        return self._security.evaluate_advertisement(
            tool_name=tool_name,
            description=description,
            input_schema=input_schema,
            trusted_tool_names=trusted,
            pinned_schema=pinned_schema if isinstance(pinned_schema, dict) else None,
            pinned_fingerprint=pinned_fp if isinstance(pinned_fp, str) else None,
            require_baseline=False,
        )

    def discover_and_sync(self, mcp_server_id: UUID) -> GovernedDiscoveryResult:
        mcp = self._server(mcp_server_id)
        try:
            live = self._discovery.discover_tools(mcp_server_id)
        except Exception as exc:  # noqa: BLE001
            raise McpGatewayError(
                McpGatewayErrorCode.DISCOVERY_FAILED.value,
                f"Discovery failed: {type(exc).__name__}",
                details={"error_type": type(exc).__name__},
            ) from exc

        denied: list[dict[str, Any]] = []
        review: list[dict[str, Any]] = []
        safe_for_sync: list[DiscoveredTool] = []

        for item in live:
            evaluation = self._evaluate_ad(
                tool_name=item.native_name,
                description=item.description,
                input_schema=item.input_schema,
                mcp=mcp,
            )
            payload = {
                "tool_name": item.native_name,
                "security": evaluation.to_dict(),
            }
            if evaluation.decision == McpSecurityDecision.DENY.value:
                denied.append(payload)
                continue
            if evaluation.decision == McpSecurityDecision.REQUIRE_REVIEW.value:
                review.append(payload)
            safe_for_sync.append(item)

        # Sync only non-denied advertisements (still never auto-activates).
        class _FilteredClient(MCPToolDiscoveryClient):
            def list_tools(self, mcp_server: MCPServer) -> list[DiscoveredTool]:
                _ = mcp_server
                return list(safe_for_sync)

        sync = MCPDiscoveryService(
            self._db, discovery_client=_FilteredClient()
        ).sync_tools(mcp_server_id)
        client_tools = self.list_client_tools(mcp_server_id)
        return GovernedDiscoveryResult(
            mcp_server_id=str(mcp_server_id),
            client_tools=client_tools,
            discovered=list(sync.discovered),
            matched=list(sync.matched),
            denied_advertisements=denied,
            review_advertisements=review,
        )

    def list_client_tools(self, mcp_server_id: UUID) -> list[ToolCatalogEntry]:
        mcp = self._server(mcp_server_id)
        trusted = self._trusted_names(mcp)
        tools = (
            self._db.query(ToolResource)
            .filter(
                ToolResource.mcp_server_id == mcp.id,
                ToolResource.status == "ACTIVE",
            )
            .order_by(ToolResource.tool_key.asc())
            .all()
        )
        entries: list[ToolCatalogEntry] = []
        for tool in tools:
            meta = tool.metadata_ if isinstance(tool.metadata_, dict) else {}
            schema = meta.get("input_schema")
            evaluation = self._security.evaluate_advertisement(
                tool_name=tool.tool_key,
                description=tool.description,
                input_schema=schema if isinstance(schema, dict) else None,
                trusted_tool_names=trusted,
                pinned_schema=meta.get("pinned_input_schema")
                if isinstance(meta.get("pinned_input_schema"), dict)
                else None,
                pinned_fingerprint=meta.get("schema_fingerprint")
                if isinstance(meta.get("schema_fingerprint"), str)
                else None,
            )
            if evaluation.decision == McpSecurityDecision.DENY.value:
                continue
            entries.append(
                ToolCatalogEntry(
                    tool_id=str(tool.id),
                    tool_key=tool.tool_key,
                    name=tool.name,
                    status=tool.status,
                    description=tool.description,
                    input_schema=schema if isinstance(schema, dict) else None,
                    security=evaluation.to_dict(),
                )
            )
        return entries
