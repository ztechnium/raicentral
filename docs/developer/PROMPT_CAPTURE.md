# Prompt capture and version attribution (RAI-WP29)

**Status:** Core  
**Depends on:** RAI-WP28 (trajectory observability), WP5 evidence trajectories

Operators can **opt in** to storing observed prompt bodies, **link** those captures to governed agent versions and prompt catalog versions, apply **retention** that purges bodies while keeping attribution, and rely on **secret redaction** on every retained body.

## Opt-in capture

Body capture is **opt-in per agent version** via:

`PUT /v1/registry/agent-versions/{id}/content-capture`

```json
{
  "prompt": "REDACTED",
  "model_response": "FULL",
  "retention_days": 30,
  "link_prompt_catalog": true
}
```

| Field | Meaning |
|---|---|
| `prompt` / `model_response` | Content handling mode. Unset kinds are **not** captured. |
| `retention_days` | Days until prompt **body** purge eligibility (default 90). |
| `link_prompt_catalog` | Attempt catalog attribution (default true). |

Modes: `FULL`, `REDACTED`, `HASH_ONLY`, `METADATA_ONLY`, `DO_NOT_STORE`.

Gateway path `TrajectoryService.record_gateway_content` stores nothing when the agent version has no prompt mode (negative path covered by existing tests).

## Version links

When a prompt body is captured, a `prompt_capture_records` row stores:

| Field | Source |
|---|---|
| `agent_id` / `agent_version_id` | Runtime trajectory |
| `prompt_id` / `prompt_version` | Explicit payload ids, or template fingerprint match |
| `attribution_method` | `EXPLICIT` \| `FINGERPRINT` \| `AGENT_VERSION_ONLY` \| `NONE` |
| `template_fingerprint` | SHA-256 of normalized prompt text |

Unknown catalog ids never become `EXPLICIT` links (fail closed → `AGENT_VERSION_ONLY`).

### APIs

| Endpoint | Permission |
|---|---|
| `GET /v1/prompt-capture/records` | `evidence:read` |
| `GET /v1/prompt-capture/records/{id}` | `evidence:read` |
| `GET /v1/prompt-capture/events/{event_id}/attribution` | `evidence:read` |
| `GET /v1/observed-prompts` | includes version attribution fields when a capture record exists |

## Retention

Prompt-body retention is separate from full trajectory purge:

1. Capture records get `eligible_for_purge_at` from `retention_days`.
2. `GET /v1/prompt-capture/retention/eligible` lists expired bodies (`evidence:manage`).
3. `POST /v1/prompt-capture/records/{id}/purge-content` strips event payload bodies and artifact inline content; **attribution metadata is retained**.
4. With `RETENTION_PURGE_ENABLED=true` the runtime worker does step 3 for you. It is off by default. See [Scheduled maintenance](../operations/SCHEDULED_MAINTENANCE.md).
5. Trajectory **legal hold** blocks content purge (`LEGAL_HOLD_ACTIVE`).

## Redaction

- Content handling always runs `redact_secrets` before persistence when text is retained.
- `REDACTED` also replaces personal data that has a recognizable format (email, phone, payment card, IBAN, US SSN, passport, Egyptian, Saudi and UAE identifiers) with placeholders. This is always on and does not depend on guardrail settings. `FULL` removes secrets only.
- Names and addresses are not recognized. Use `HASH_ONLY`, `METADATA_ONLY` or `DO_NOT_STORE` when they must not be kept.
- WP28 exports still secret-scrub independently of content-export permission.
- Content read/export remains gated by `evidence:content:read` / `evidence:content:export`.

## Non-goals

- Evaluation datasets / UI (RAI-WP30)
- Premium SIEM connectors (RAI-WP42)
- Changing client-hook observation semantics beyond attribution enrichment
