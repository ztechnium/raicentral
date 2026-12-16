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
| DB | `tenants` table; `tenant_id` on memberships, governance profiles, outbox |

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
