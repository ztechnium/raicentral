# Basic evidence and compliance reports (RAI-WP37)

Core operators can register control frameworks, inspect illustrative
NIST AI RMF / ISO/IEC 42001 / EU AI Act mappings, review control
effectiveness, run review and exception lifecycles, and manually export
a compliance JSON package.

**This is not a certification claim.** Exports always set
`certification_claim: false`.

## APIs

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/compliance/frameworks` | Framework registry (pilot + NIST/ISO/EU) |
| `POST` | `/v1/compliance/frameworks/ensure` | Seed pilot pack + illustrative mappings (platform) |
| `GET` | `/v1/compliance/mappings?external_framework=` | Control mappings |
| `GET` | `/v1/compliance/report` | Live report + control effectiveness |
| `POST` | `/v1/compliance/export` | Manual JSON export with digest |

Related lifecycle APIs (WP8):

- `/v1/governance-reviews` and `/decide`
- `/v1/governance-exceptions` approve / reject / revoke
- `/v1/evidence-packages`

## Console

Risk navigation:

- `/risk/compliance` — registry, mappings, effectiveness, export
- `/risk/reviews` — review decide actions
- `/risk/exceptions` — exception lifecycle actions
- `/risk/evidence-packages` — package list + JSON download

## Dependencies

Builds on WP8 control frameworks, WP11/WP14 evidence patterns, and WP32
gate evidence. Premium compliance packs remain WP43.
