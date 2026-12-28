# Generic audit and SIEM export (RAI-WP12)

**Status:** Canonical Core architecture  
**Edition:** Core (not premium)

RaiCentral packages tamper-evident audit entries (RAI-WP11) into a **versioned, signed, redacted** export envelope and delivers them through a **durable outbox** with retries and deduplication.

## Event schema

Schema version: `raicentral.audit.v1`

| Field | Description |
|---|---|
| `schema_version` | Constant version id for SIEM parsers |
| `event_id` | Stable id (`audit:<entry_hash>`) used for deduplication |
| `event_type` | Governance / audit event type |
| `occurred_at` | ISO-8601 timestamp |
| `actor` / `resource_ref` | Optional attribution |
| `seq` / `entry_hash` | Link back to the audit chain |
| `payload` | Redacted nested payload |
| `payload_digest` | Canonical digest of the redacted payload |
| `producer` | `raicentral` |

## Signing

Export envelopes are signed with HMAC-SHA256 over the canonical field subset (payload body excluded; covered by `payload_digest`). Key material reuses `AUDIT_INTEGRITY_HMAC_KEY` / WP11 resolution rules.

Receivers should verify `X-RaiCentral-Signature` (or the envelope signature field) before trusting the event.

## Outbox and delivery

- Table: `siem_export_outbox`
- Unique `event_id` prevents duplicate enqueue
- Failures increment `attempt_count`, set `last_error`, and delay `available_at` (exponential backoff)
- Default sink: structured log; when `SIEM_ENDPOINT` is set, HTTP POST of the signed envelope
- Native Splunk / Sentinel / QRadar connectors remain **RAI-WP42**

The runtime-events worker queues every sealed audit entry (see [Tamper-evident audit trail](TAMPER_EVIDENT_AUDIT.md)) and delivers the outbox alongside webhooks.

## Redaction

Sensitive keys and secret-shaped strings are redacted before the row is persisted (same primitives as evidence redaction). Secrets must never leave the outbox in cleartext.

## Non-claims

This package does not certify regulatory compliance and does not replace vendor-specific SIEM parsers. It provides a generic, verifiable export path for Core deployments.
