# Routing and fallback (RAI-WP19)

**Edition:** Community Core (Apache-2.0)  
**Repository:** `ztechnium/raicentral`  
**Depends on:** RAI-WP18 Cross-provider model management

## What it is

Named **route profiles** select among registered provider/model candidates with:

- Load balancing (`PRIORITY`, `ROUND_ROBIN`, `WEIGHTED`)
- Process-local **circuit breakers** (CLOSED → OPEN → HALF_OPEN)
- **Policy-checked fallback** after upstream 5xx / transport errors

Fallback never bypasses catalog allowlists, residency checks, or RuntimeGateway authorization. Community Edition does not require a premium license.

## Route header

Send `x-rai-route: <profile-name>` on a provider-compatible request. The gateway rewrites the request model (and provider path when needed), authorizes the selected candidate, and forwards only after ALLOW.

## Admin API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/providers/routing/profiles` | List profiles |
| `POST` | `/v1/providers/routing/profiles` | Create profile |
| `GET` | `/v1/providers/routing/profiles/{name}` | Get profile |
| `PATCH` | `/v1/providers/routing/profiles/{name}` | Update profile |
| `POST` | `/v1/providers/routing/evaluate` | Dry-run selection (no upstream) |
| `GET` | `/v1/providers/routing/circuits` | Circuit breaker snapshot |

Example profile body:

```json
{
  "name": "chat-primary",
  "strategy": "PRIORITY",
  "circuit_failure_threshold": 3,
  "circuit_recovery_seconds": 30,
  "candidates": [
    {"provider": "openai", "model_name": "gpt-primary", "priority": 10, "weight": 1},
    {"provider": "openai", "model_name": "gpt-backup", "priority": 20, "weight": 1}
  ]
}
```

## Fail-closed behavior

| Condition | Result |
|---|---|
| Unknown / inactive route | `404` / `400`, no upstream |
| All candidates disabled, OPEN, or allowlist DENY | `503 NO_ELIGIBLE_CANDIDATES` |
| Selected candidate policy DENY at authorize | try next eligible candidate |
| `REQUIRE_APPROVAL` | return `409` (no silent fallback) |
| Upstream 5xx / transport error | open/trip circuit; try next eligible |
| Client 4xx from upstream | return as-is (no fallback) |

## Open-core boundaries

| Repository | Role |
|---|---|
| `ztechnium/raicentral` | This routing feature (Core) |
| `ztechnium/raicentral-enterprise` | Premium extensions only |
| `ztechnium/raicentral-cloud` | Hosted tenant provisioning/billing |

## Verification

```bash
uv run pytest tests/provider_gateway/test_routing_fallback_wp19.py -q
```
