# Policy lifecycle and policy-as-code (RAI-WP54)

Versioning, history, lint, simulation, import/export, and basic publish
approvals for AI system policy collections. Powered by Ztechnium.

Depends on RAI-WP01 (enforcement) and RAI-WP08 (governance / exceptions).

## Bundle schema

Exported and imported documents use `rai.policy_bundle.v1` containing:

- `policy_collection`
- `content_rules`
- `tool_rules`

## Revision statuses

`DRAFT` → `PENDING_APPROVAL` → `PUBLISHED` (or `REJECTED`)

Lint errors block import and publish unless an existing governance
`exception_id` is linked on publish request.

## APIs

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/ai-systems/{id}/policy-lifecycle/export` | Export live or revision bundle |
| `POST` | `/v1/ai-systems/{id}/policy-lifecycle/snapshot` | Capture live → DRAFT revision |
| `POST` | `/v1/ai-systems/{id}/policy-lifecycle/import` | Import bundle as DRAFT |
| `POST` | `/v1/ai-systems/{id}/policy-lifecycle/lint` | Lint a bundle |
| `POST` | `/v1/ai-systems/{id}/policy-lifecycle/simulate` | Dry-run tool decision |
| `GET` | `/v1/ai-systems/{id}/policy-lifecycle/history` | Revision history |
| `POST` | `.../revisions/{rid}/request-publish` | DRAFT → PENDING_APPROVAL |
| `POST` | `.../revisions/{rid}/approve` | Apply + PUBLISHED |
| `POST` | `.../revisions/{rid}/reject` | PENDING → REJECTED |

Simulation never mutates live rules (`mutates_live_rules: false`).

Exceptions reuse `/v1/governance-exceptions` (no duplicate model).

## Related

- Backend: `src/rai_gateway/policy/lifecycle.py`
- Migration: `alembic/versions/y3z4a5b6c7d8_wp54_policy_revisions.py`
