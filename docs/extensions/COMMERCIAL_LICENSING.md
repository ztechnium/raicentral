# Commercial licensing and distribution (RAI-WP48)

**Status:** Core/Premium license infrastructure  
**Depends on:** RAI-WP08 open-core extensions, RAI-WP39 tenant isolation

This package provides **signed, versioned entitlement documents** and **distribution channel metadata** for optional premium extensions. It does **not** launch commercial product modules (those remain P2) and it does **not** restrict Core governance.

## Rules

1. Licenses gate **premium activation** only (`EntitlementService` / `require_extension`).
2. Core authorize / message / handoff / policy paths **must not** import `rai_gateway.licensing`.
3. Expired, revoked, downgraded, or invalid signatures → premium inactive; Core continues.
4. Private extension packages are **descriptors** (uri + checksum). Remote code loading is out of scope.

## License document (`license.document.v1`)

Fields include extension id/version, optional tenant id, validity window, distribution channel, features, and an `hmac-sha256:` signature over the canonical payload.

Signing key: `RAI_LICENSE_SIGNING_KEY` (required for production; tests may use the documented development fallback).

## Distribution channels

| Channel | Meaning |
|---|---|
| `PUBLIC_OSS` | Public/open distribution; signed license not required |
| `PRIVATE_EXTENSION` | Private package descriptor; signed license required for activation |

## Safe expiry / downgrade

`LicenseService.apply_license()` writes `ACTIVE` or `INACTIVE` into `extension_entitlements`. Expiry never disables Core DENY/ALLOW evaluation.

## Related

- `docs/extensions/OPEN_CORE_EXTENSIONS.md`
- Alembic merge head `p4q5r6s7t8u9` (WP08 + WP39)
