# Tenant isolation verification (RAI-WP49)

**Status:** Core defensive regression harness  
**Edition:** Core (not premium)  
**Depends on:** RAI-WP39 tenant isolation architecture

This document describes the **verification matrix** that proves tenant isolation holds under negative probes. It is **not** a penetration-test report, certification, or claim of complete coverage of every legacy table.

## Scope

| Surface | What is verified |
|---|---|
| IDOR | `assert_same_tenant` denies foreign resource ids |
| SQL | `filter_by_tenant` excludes foreign `event_outbox` rows |
| Jobs | Envelopes require `tenant_id`; conflicting payload tenant rejected |
| Events | Outbox rows/payloads bind tenant; foreign filter returns empty |
| Cache | `tenant_cache_key` isolates values for identical logical keys |
| Export | Mocked export includes only caller-tenant synthetic resources |
| Credentials | Synthetic credential presentment is tenant-bound |
| Migration / restore | Default tenant ensure + mocked backup restore same-tenant only |

## Method

1. Build two synthetic tenants (A/B) with inert resource ids.
2. Exercise each surface through `rai_gateway.tenancy.verification`.
3. Side effects use in-memory / mocked adapters only (no live vaults, SIEM, or cloud restore).
4. Record PASS / FAIL / PARTIAL with evidence strings.

Entry point: `run_tenant_isolation_verification(db)` → `VerificationReport`.

## Explicit non-claims

- No regulatory certification.
- No guarantee that every historical table already has a `tenant_id` column.
- Surfaces marked PARTIAL (if any) require follow-on schema or adapter work; they must not be reported as PASS.

## Related

- Architecture: `docs/architecture/TENANT_ISOLATION.md`
- Ownership map: `docs/operations/TENANT_OWNERSHIP_MAP.md`
- Lifecycle provisioning: RAI-WP50
