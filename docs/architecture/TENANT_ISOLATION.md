# Tenant isolation architecture (RAI-WP39)

**Status:** Canonical architecture for Core  
**Edition:** Core (not premium)

RaiCentral isolates customer data by **tenant**. A tenant is one customer organization. Subsidiaries, company groups, and parent/child tenant trees are out of scope.

## Modes

| Mode | Setting | Behavior |
|---|---|---|
| Single (default) | `TENANCY_MODE=single` | One default tenant. Community Edition UX: no tenant switcher. Existing single-org installs migrate into `slug=default`. |
| Multi | `TENANCY_MODE=multi` | Memberships bind users to tenants. `X-Tenant-ID` may select among tenants the caller **already belongs to**. Spoofed ids are denied. |

Core governance and runtime enforcement do **not** require a premium license.

## Context surfaces

| Surface | Mechanism |
|---|---|
| API | `TenantContext.tenant_id` via `require_tenant` / `resolve_tenant_context` |
| Process / jobs | `rai_gateway.tenancy.context.tenant_scope` + `tenant_job_envelope` |
| Cache | `tenant_cache_key` (policy cache prefixes when a tenant is bound) |
| Events | `event_outbox.tenant_id` + payload `tenant_id` via outbox helpers |
| Storage | `tenant_storage_key` for tenant-aware object paths |
| DB | `tenants` table; `tenant_id` on AI systems, organization records, memberships, governance profiles, outbox. See below. |

## Registry and organization data

In multi mode each database session carries the tenant of the caller
(`rai_gateway.core.tenant_scope`). A session event adds the tenant condition to every ORM
select, update and delete, so no service can forget it:

- Tables with `tenant_id` are compared directly.
- Tables with `ai_system_id` follow their AI system. A record for the whole
  organization (no AI system) follows its own `tenant_id`.
- Other tables follow a foreign key to one of these.

| Session | What it sees |
|---|---|
| Signed-in user | The tenant from their membership (`X-Tenant-ID` when they have several) |
| Agent, virtual key, OIDC or mTLS identity | The tenant of its AI system |
| User without a usable tenant | Nothing |
| Platform administrator without a membership, admin console, command line | Every tenant |
| Worker | One tenant at a time where a task creates records or sends events |

New rows get the tenant of the session. A row that points at another tenant's record is
refused. Another tenant's record answers `404`, as if it did not exist.

`tenant_id IS NULL` means the default tenant. Rows from single mode therefore stay with it
when you change to multi mode, without a backfill.

**Shared by the whole installation:** users and platform roles, the legacy prompt catalog
and its `/v1/execute` audit, RAG domains, control frameworks, enterprise risk references,
pricing, provider settings, onboarding AI configuration, extension licenses, background
jobs, the sealed audit chain and SIEM export. `INSTALLATION_TABLES` is the full list, and
a test fails when a new table is not classified. Built-in (`PLATFORM`) catalog entries
are visible to every tenant.

Things to know:

- `system_key` and `agent_key` are unique in the installation. A tenant that picks a key
  already used by another gets an error, which tells it that the key exists.
- Core statements on tables and raw SQL bypass the filter. Do not use them on tenant data.
- `purge` refuses a tenant that still owns AI systems, runtime identities or policies.
  RAI does not delete them for you.
- Organization reset is refused in multi mode, because it empties every table.
- PostgreSQL row-level security is not used. The filter is in the application.

## Migration from single organization

Alembic revision `k7l8m9n0o1p2`:

1. Creates `tenants`.
2. Seeds `default` from `organization_governance_profiles` when present.
3. Backfills `tenant_id` on memberships, the governance profile, and outbox rows.
4. Scopes membership uniqueness to `(user_id, role, tenant_id)`.

## Negative guarantees

- Cross-tenant resource access → `NOT_ALLOWED` (`assert_same_tenant`).
- `X-Tenant-ID` without membership → deny.
- Job envelopes without `tenant_id` → rejected by `parse_job_envelope`.
- No `parent_tenant_id` (or equivalent) on the tenant model.

Adversarial expansion continues in **RAI-WP49** — see `docs/security/TENANT_ISOLATION_VERIFICATION.md` for the defensive verification matrix (synthetic tenants, mocked integrations).

## SaaS lifecycle hooks (RAI-WP50 companion)

Core exposes thin operator primitives under `/admin/api/saas/tenants*` for the
private `raicentral-cloud` control plane:

- create tenant
- set status (`ACTIVE` ↔ `SUSPENDED` → `OFFBOARDING`)
- seed owner membership
- export summary (no secrets)
- purge after offboarding

Quotas, retention holds, owner invite tokens, and operator orchestration live
in **`ztechnium/raicentral-cloud`**, not in Community Edition.
