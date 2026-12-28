# Instance / tenant data model

RaiCentral Core isolates customers by **tenant** (RAI-WP39). Community Edition defaults to `TENANCY_MODE=single`: one default tenant, no tenant switcher in the console.

## Tables

- `tenants` — customer isolation boundary (`slug`, `status`). No parent/subsidiary columns.
- `organization_memberships` — user ↔ governance role **within a tenant** (`tenant_id`)
- `ai_systems` and the other registry and organization tables — `tenant_id`; `NULL` means the default tenant
- `departments` — directory of a tenant
- `organization_governance_profiles` — company profile bound to a tenant (`tenant_id`, CE keeps `singleton_key=default`)
- `event_outbox.tenant_id` — tenant-scoped durable events

## API authorization

Product APIs resolve `TenantContext` from memberships. In multi mode, `X-Tenant-ID` may select among tenants the caller already belongs to. Callers cannot invent access with a foreign tenant header.

See [Tenant isolation architecture](../architecture/TENANT_ISOLATION.md).
