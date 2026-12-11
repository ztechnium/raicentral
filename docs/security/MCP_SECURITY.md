# MCP security hardening (RAI-WP15)

**Status:** Canonical Core architecture  
**Edition:** Core (not premium)

Defensive controls for MCP tool advertisements, invocations, and results. This package does **not** run autonomous offensive tests or live exploit development. The governed MCP gateway product surface is **RAI-WP24** (`docs/developer/MCP_GATEWAY.md`).

## Controls

| Control | Behavior |
|---|---|
| Tool poisoning | Detect instruction-injection cues in descriptions; flag newly introduced privileged schema parameters |
| Schema drift | Compare live schema fingerprint to a pinned baseline (`metadata.pinned_input_schema` / fingerprint) |
| Typosquatting | Near-miss detection against trusted catalog tool keys |
| Argument validation | Lightweight JSON Schema subset check before invocation |
| Result validation | Optional output schema check after tool response |

Decisions: `ALLOW`, `REQUIRE_REVIEW` (medium findings), `DENY` (high/critical). Fail closed on high-severity findings.

## Integration notes

- Discovery must continue to land unknown tools as `DISCOVERED` / unclassified (never auto-activate).
- Call `McpSecurityService.evaluate_advertisement` when syncing live MCP tool lists.
- Call `evaluate_invocation` / `evaluate_result` on the enforcement path before/after controlled execution.
- WP04 host/SSRF endpoint checks remain authoritative for network boundary; this package covers tool identity and schema integrity.

## Testing

Regression fixtures under `tests/mcp_security/fixtures_inert.py` are inert (no network, no side effects). Attack-shaped strings exist only as static description samples for detectors.
