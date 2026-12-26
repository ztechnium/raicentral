# Tamper-evident audit trail (RAI-WP11)

**Status:** Canonical Core architecture  
**Edition:** Core (not premium)

RaiCentral records a hash-chained audit trail with signed checkpoints so mutation or deletion can be detected without trusting the writer path alone.

## Components

| Piece | Role |
|---|---|
| `audit_trail_entries` | Contiguous sequence; each `entry_hash` binds `prev_hash` + canonical payload metadata |
| `audit_checkpoints` | Trusted anchors: HMAC-SHA256 over `{from_seq,to_seq,entry_count,chain_root,key_id}` |
| `AuditIntegrityService` | Append + checkpoint creation |
| `verify_chain` / `verify_checkpoint` | Independent verifier (pure; usable offline with exported rows + key) |

Canonical serialization reuses `identity.authority_snapshot.canonical_json` / `digest_payload`.

## What is recorded

`rai-worker runtime-events` (the `rai-runtime-worker` service in Docker Compose, `runtimeWorker` in Helm) copies each new row into the chain on every pass:

| `event_type` | Source |
|---|---|
| `runtime.decision` | Finalized runtime enforcement receipts |
| `runtime.execution` | Completed executions |
| `admin.action` | `admin_audit` rows |

Entries hold identifiers, decisions and digests, not prompts or tool arguments. Each entry is queued for SIEM export, and a checkpoint is signed at least hourly while there are new entries. Until the worker has run, a new row is not yet protected; the `pending` count shows how many are waiting. After an upgrade the worker also seals the existing history, and exports it to SIEM.

`GET /v1/audit-integrity/verify` (`audit:read`) recomputes the newest entries (5,000 by default) and their checkpoints.

## Keys

- Prefer `AUDIT_INTEGRITY_HMAC_KEY` (and optional `AUDIT_INTEGRITY_KEY_ID`).
- Production refuses to sign without a dedicated key. Entries are still chained, but nothing is signed or exported.
- Non-production may fall back to `JWT_SECRET_KEY` for local development only.

## Retention and deletion detection

A checkpoint is a **trusted anchor** for its sequence range. Verifiers detect:

- Payload / hash tampering (`PAYLOAD_TAMPER`, `ENTRY_HASH_MISMATCH`, `PREV_HASH_MISMATCH`)
- Missing or non-contiguous sequences (`SEQUENCE_GAP`, `CHECKPOINT_COUNT_MISMATCH`)
- Invalid checkpoint signatures (`CHECKPOINT_SIGNATURE_INVALID`)

Export/SIEM packaging is **RAI-WP12** (see [SIEM_EXPORT.md](SIEM_EXPORT.md)). This package does not claim regulatory certification.
