# Registry tenant isolation: audit and remediation plan (for review)

Status: **done, with a different design**. See "Registry and organization data" in
[Tenant isolation architecture](architecture/TENANT_ISOLATION.md). The text below is the
original audit and is kept for history.

## Audit (HEAD of `feat/role-based-home-dashboards`)

Measured by introspecting `Base.metadata`:

| Item | Count |
|---|---|
| Tables | 207 |
| Tables with a `tenant_id` column | 8 (`organization_memberships`, `organization_governance_profiles`, `event_outbox`, `finops_metering_spans`, `finops_usage_reservations`, `finops_usage_settlements`, `gateway_cache_policies`, `prompt_capture_records`) |
| Tables without `tenant_id` | 199, including the root `ai_systems` |
| Of those, tables carrying `ai_system_id` | 48 |

Consequences:

* Tenancy is enforced at the **membership** layer. `resolve_tenant_for_memberships` plus `X-Tenant-ID` decide which memberships act, and cross-tenant header use is rejected (tested).
* Registry rows (systems, agents, versions, incidents, reviews, assessments, exceptions, ...) are **not** partitioned. Two tenants in one deployment (`TENANCY_MODE=multi`) would see the same registry, and a membership in tenant A is not a barrier to reading tenant B's systems.
* The `single` mode (Community Edition, one tenant per deployment) is unaffected.
* Dashboard scoping for Business Owner, AI System Owner and the profile roles is by *assigned system*, so it is safe in either mode. Org-wide roles are org-wide across everything in the database.

## Why this was not changed in the PR

Adding `tenant_id` to the root table and the 48 system-scoped tables changes every query path, needs a backfill for existing rows, and changes uniqueness (for example `system_key`). That is a breaking, data-migrating change.

## Proposed plan

1. **Decide the tenancy contract**: is `multi` supported for the registry in this release? If not, make `TENANCY_MODE=multi` refuse to start while registry tenancy is missing (fail closed) as an immediate, non-breaking safeguard.
2. **Root first**: add nullable `ai_systems.tenant_id` (FK to tenants) with an index. Backfill from the single existing tenant (single-mode deployments have exactly one). Migration is additive and reversible.
3. **Derive, do not duplicate**: for the 48 child tables with `ai_system_id`, enforce tenancy through the parent join (`ai_systems.tenant_id`) in one shared query helper (`registry.ownership` already centralizes scoping) rather than 48 new columns. Tables with no system link (the remaining ~150, mostly platform config) are classified as platform-global or tenant-owned in a table-by-table review.
4. **Enforce at one choke point**: extend `scoped_system_ids` / a new `tenant_system_ids(db, tenant)` so every list/read path filters by tenant; add a deny-by-default check for single-object reads (404 for another tenant's id).
5. **Make it non-nullable** only after a release in which writes always stamp `tenant_id` and an audit query shows zero NULL rows.
6. **Tests first**: a parametrized cross-tenant test per route family (the existing real-HTTP harness in `tests/authorization/test_profile_scope_http.py` already creates two tenants) plus an architecture test that fails when a new table with `ai_system_id` is added without a tenancy classification.
7. **Rollout**: migration in release N (nullable, stamped on write), enforcement behind a feature flag in N+1, flag default on in N+2, NOT NULL in N+3.

Open questions for review: tenant model for platform-global tables (policies, pricing catalogs), whether `system_key` becomes unique per tenant, and the expected maximum tenants per deployment.
