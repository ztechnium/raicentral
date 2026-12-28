# MCP gateway (RAI-WP24)

RaiCentral Community Edition provides a **governed MCP gateway** so tool discovery and tool calls use runtime identity, WP15 MCP security, and enforcement receipts. Core governance does not require a premium license.

## What it governs

| Path | Behavior |
|---|---|
| Discovery | Live ads evaluated with WP15; poisoned/denied tools excluded; sync never auto-activates (`DISCOVERED` only) |
| Client catalog | `ACTIVE` tools that pass advertisement security |
| Tool call | Schema/trusted-tool checks → optional WP23 guardrails → `RuntimeGateway` (`MCP_TOOL_CALL` / `MCP_PROXY`) → receipt |

## HTTP API

- `GET /v1/mcp-gateway/servers/{mcp_server_id}/tools` — client-visible ACTIVE catalog
- `POST /v1/mcp-gateway/servers/{mcp_server_id}/discover` — governed discover + sync
- `POST /v1/mcp-gateway/servers/{mcp_server_id}/tools/call` — governed call

| Endpoint | Who can call it |
|---|---|
| `tools` | An agent with a valid `X-Rai-Runtime-Credential`, or a signed-in user with `registry:read` |
| `discover` | A signed-in user with `registry:write` (it writes to the registry) |
| `tools/call` | An agent with a valid `X-Rai-Runtime-Credential`. A missing or unknown credential gets `401` before the tool or its arguments are checked. |

## Identity and receipts

Calls without a valid runtime credential are denied. Allowed calls produce a runtime enforcement receipt with `execution_source=MCP_PROXY`. GatewayAction carries argument digests and keys only — not raw argument bodies.

## Integration example

See `examples/mcp_gateway_client/README.md` for a minimal Python flow:

1. Discover (admin/operator)
2. List ACTIVE tools (agent runtime)
3. Call with runtime credential + optional delegation id
4. Persist/inspect `receipt_id`

## Related

- MCP security controls: `docs/security/MCP_SECURITY.md` (WP15)
- Runtime gateway boundary: `docs/network-rai/01-runtime-gateway-boundary.md`
- Programmable guardrails on TOOL surface: `docs/developer/PROGRAMMABLE_GUARDRAILS.md` (WP23)
