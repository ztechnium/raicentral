# Virtual keys and rate limits (RAI-WP20)

**Edition:** Community Core (Apache-2.0)  
**Repository:** `ztechnium/raicentral`  
**Depends on:** RAI-WP17 Unified AI Gateway, RAI-WP03 Runtime reliability

## What it is

**Virtual keys** are scoped, revocable client credentials for the Unified AI Gateway. They bind to a runtime identity so Core governance still evaluates AI system / agent / version eligibility, while adding product controls:

- Provider / model / environment **scope**
- **RPM** (requests per minute) and **TPM** (tokens per minute) limits
- Optional longer-window **token budget**
- Independent **revocation** (without revoking the whole runtime identity)
- **Concurrent-safe** reserve / settle / release of usage windows

Community Edition does not require a premium license. Upstream provider secrets never leave the gateway.

## Credential shape

Issued once at create time:

```text
rai_vk_<prefix>.<secret>
```

Only `key_prefix` and SHA-256 `key_hash` are stored. Present the plaintext via the same headers as runtime credentials (`Authorization: Bearer` or `X-RAI-Agent-Key`). Existing `rai_rt_…` runtime credentials continue to work unchanged.

## Admin API

Management routes require a human session. Runtime credentials and virtual keys cannot list, issue, or revoke keys. The server records the authenticated actor; `created_by` / `revoked_by` in the request body are ignored.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| `GET` | `/v1/providers/virtual-keys` | `virtual_keys:read` | List keys (optional `runtime_identity_id`) |
| `POST` | `/v1/providers/virtual-keys` | `virtual_keys:issue` | Issue key (returns `plaintext_secret` once) |
| `GET` | `/v1/providers/virtual-keys/{id}` | `virtual_keys:read` | Get metadata (never the secret) |
| `POST` | `/v1/providers/virtual-keys/{id}/revoke` | `virtual_keys:revoke` | Revoke key |
| `GET` | `/v1/providers/virtual-keys/{id}/usage` | `virtual_keys:read` | Current window usage / reservations |

Issue responses set `Cache-Control: no-store`. Metadata keys are allowlisted (`description`, `owner`, `purpose`, `environment_label`) and must not contain secrets. Named providers and models must exist in the gateway catalog; unknown names are rejected rather than treated as aliases.

The control plane shows **Virtual API Keys** on each runtime identity. Empty scope lists remain unrestricted for that dimension; the issue form requires an explicit confirmation before issuing an unrestricted key.

Example issue body:

```json
{
  "name": "support-bot-prod",
  "runtime_identity_id": "<uuid>",
  "allowed_providers": ["openai"],
  "allowed_models": ["gpt-4o-mini"],
  "allowed_environments": ["production"],
  "rpm_limit": 60,
  "tpm_limit": 100000,
  "budget_token_limit": 1000000,
  "budget_window_seconds": 3600
}
```

Empty scope lists mean unrestricted for that dimension.

## Enforcement behavior

| Condition | HTTP | Upstream |
|---|---|---|
| Unknown / revoked / expired virtual key | `401` | no |
| Provider / model / environment outside scope | `403 VIRTUAL_KEY_SCOPE_DENIED` | no |
| RPM or TPM exceeded | `429` | no |
| Token budget exceeded | `403 VIRTUAL_KEY_BUDGET_EXCEEDED` | no |
| Governance DENY | `403` (policy) | no; reservation released |
| ALLOW | provider-native | yes; usage settled after the call |

Reservations use database row locks (`SELECT … FOR UPDATE`) so concurrent requests cannot oversubscribe the same window.

## Open-core repository boundaries

| Repository | Role |
|---|---|
| `ztechnium/raicentral` | This feature (Core) |
| `ztechnium/raicentral-enterprise` | Premium extensions only |
| `ztechnium/raicentral-cloud` | Hosted SaaS provisioning/billing/ops |

## Verification

```bash
uv run pytest tests/provider_gateway/test_virtual_keys_wp20.py tests/provider_gateway/test_virtual_keys_rbac_byok.py -q
```

Related: `tests/provider_gateway/test_unified_ai_gateway_wp17.py`, `test_routing_fallback_wp19.py`, [PROVIDER_CONNECTIONS_BYOK.md](./PROVIDER_CONNECTIONS_BYOK.md).
