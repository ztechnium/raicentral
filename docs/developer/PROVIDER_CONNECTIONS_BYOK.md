# Provider connections and BYOK

**Edition:** Community Core (Apache-2.0)  
**Repository:** `ztechnium/raicentral`  
**Depends on:** RAI-WP17 Unified AI Gateway, provider credential isolation

## What it is

A **provider connection** is a customer-owned upstream credential stored as a secret reference. The application database never stores the raw OpenAI (or other provider) secret. A runtime identity may call a provider only when an active grant authorizes that connection for the same provider, environment, and model scope.

Virtual API keys authenticate the caller to RaiCentral. They are not upstream provider keys and they do not expand runtime authority.

## Secret backend

This Community Edition management surface currently accepts **ENVIRONMENT** secret references only. The variable name must match `RAI_[A-Z0-9_]+`. Paths, URLs, and global process keys such as `LLM_PROVIDER_API_KEY` are rejected.

Production vault backends already exist as resolver interfaces, but they are not enabled for console onboarding until an operator configures them. ENVIRONMENT references are appropriate for controlled self-hosted and development deployments.

The variable holds what the connection type needs: an API key, the JSON of a Google service account key (`GCP_SERVICE_ACCOUNT`), or an AWS role ARN (`AWS_IAM_ROLE`) that the gateway assumes with its own AWS identity.

## Isolated routing

Set `PROVIDER_GATEWAY_ISOLATED_CREDENTIALS=true` to resolve upstream credentials from grants instead of process-wide settings. In that mode:

- Missing identity, missing grant, missing secret, or ambiguous grants **fail closed**
- The process-wide proxy does **not** retain a request database session
- Caller `Authorization` / `api-key` headers are stripped before the upstream call
- Two identities with different grants use different upstream secrets

Leave the flag **false** for single-tenant development that still injects `LLM_PROVIDER_API_KEY`. Network-enforcement profiles already enable isolated credentials; those deployments must provision grants before traffic is allowed.

## Management API

All routes require a human session and an explicit permission. Runtime and virtual credentials cannot manage connections.

| Method | Path | Permission |
|---|---|---|
| `GET` | `/v1/providers/connections` | `provider_credentials:read` |
| `POST` | `/v1/providers/connections` | `provider_credentials:manage` |
| `GET` | `/v1/providers/connections/{id}` | `provider_credentials:read` |
| `POST` | `/v1/providers/connections/{id}/validate` | `provider_credentials:manage` |
| `POST` | `/v1/providers/connections/{id}/grants` | `provider_credentials:manage` |
| `POST` | `/v1/providers/connections/{id}/rotate` | `provider_credentials:manage` |
| `POST` | `/v1/providers/connections/{id}/revoke` | `provider_credentials:manage` |
| `GET` | `/v1/providers/connections/readiness/{identity_id}` | `provider_credentials:read` |

Validation checks that the referenced secret is configured. It does **not** place a paid provider call. Responses never include the raw secret. Managers see a masked reference only.

The console page is **Organization → Provider connections**. Runtime identity pages show whether a grant is ready.

## OpenAI project keys

Prefer a project-scoped or service-account inference key created by the customer. Store it in an environment variable such as `RAI_PROVIDER_OPENAI_PROD`, register that name as the connection, then grant the connection to the runtime identity. Billing stays on the customer's provider account. RaiCentral records gateway usage and estimated cost; those figures are not a substitute for the provider invoice.

## Rotation

Start rotation with a pending `RAI_*` reference, keep the active secret until cutover, then revoke the old upstream key at the provider. Virtual key rotation and provider credential rotation are independent.

## Verification

```bash
uv run pytest tests/provider_gateway/test_virtual_keys_rbac_byok.py tests/provider_gateway/test_workload_credential_isolation.py -q
```
