# Open-core extension foundation

**Status:** Canonical for RAI-WP08

RaiCentral ships one Apache-2.0 shared core. Optional premium capabilities may
attach as **trusted in-process modules** that declare versioned contributions
(`extensions.contract.v1`) for API prefixes, UI slots, events, jobs,
permissions, and migration revisions.

## Rules

1. Core governance and security never depend on a premium entitlement.
2. Entitlements gate premium *activation* only. A core DENY remains a DENY.
3. On expiry or missing entitlement, premium routes fail closed with
   `EXTENSION_INACTIVE`; core authorize/execute paths continue unchanged.
4. Modules are explicitly registered (no remote code loading in this foundation).
5. Commercial signing and private distribution are handled in RAI-WP48
   (`docs/extensions/COMMERCIAL_LICENSING.md`).

## Admin discovery

- `GET /admin/api/extensions`
- `GET /admin/api/extensions/{extension_id}`

## Developer hook

Use `require_extension("extension.id")` as a FastAPI dependency on premium
routes only.
