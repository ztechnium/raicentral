# Identity federation (RAI-WP53)

Community Edition supports **standards-based human identity federation** for operators and product users.

## Protocols

| Protocol | Support |
|---|---|
| OIDC | Primary — verify IdP ID tokens with JWKS (`AdminOidcVerifier`) |
| SAML | Via IdP standards — federate SAML apps into an **OIDC** app (Entra / Okta). No native SAML SP in Core CE |

## Providers

Presets (no secrets) via `GET /v1/auth/federation` and `identity.federation.resolve_provider_preset`:

- **Microsoft Entra ID** — `https://login.microsoftonline.com/{tenant_id}/v2.0`
- **Okta** — `https://{okta_domain}/oauth2/default` (custom auth servers supported by editing paths)

## Login endpoints

| Endpoint | Audience |
|---|---|
| `POST /admin/api/auth/oidc` | Admin console session from IdP ID token |
| `POST /v1/auth/oidc` | Product-user session from IdP ID token |
| `POST /v1/auth/login` | Password login (unchanged) |

**Fail closed:** OIDC login does **not** auto-provision users. Email must match an existing `UserAccount`.

## Roles, departments, custom permissions

- Governance roles and departments are existing CE modules.
- Custom platform roles/permissions remain under Team & roles / admin RBAC.
- Optional claim mapping (env):
  - `ADMIN_OIDC_GROUPS_CLAIM` (default `groups`)
  - `ADMIN_OIDC_DEPARTMENT_CLAIM` (optional)
  - `ADMIN_OIDC_CLAIM_ROLE_MAP` — JSON object IdP group → `GovernanceRole`
  - `OIDC_APPLY_CLAIM_MAPPING` — when true, create/update memberships from mapped claims

## Example env (Entra)

```bash
ADMIN_OIDC_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0
ADMIN_OIDC_AUDIENCE=<app-client-id>
ADMIN_OIDC_JWKS_URL=https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys
ADMIN_OIDC_EMAIL_CLAIM=preferred_username
ADMIN_OIDC_GROUPS_CLAIM=groups
ADMIN_OIDC_CLAIM_ROLE_MAP={"rai-officers":"RAI_OFFICER","auditors":"AUDITOR"}
```

## Example env (Okta)

```bash
ADMIN_OIDC_ISSUER=https://example.okta.com/oauth2/default
ADMIN_OIDC_AUDIENCE=<okta-client-id>
ADMIN_OIDC_JWKS_URL=https://example.okta.com/oauth2/default/v1/keys
ADMIN_OIDC_EMAIL_CLAIM=email
```
