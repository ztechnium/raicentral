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

## Keys

- Prefer `AUDIT_INTEGRITY_HMAC_KEY` (and optional `AUDIT_INTEGRITY_KEY_ID`).
- Production refuses to sign without a dedicated key.
- Non-production may fall back to `JWT_SECRET_KEY` for local development only.

## Retention and deletion detection

A checkpoint is a **trusted anchor** for its sequence range. Verifiers detect:

- Payload / hash tampering (`PAYLOAD_TAMPER`, `ENTRY_HASH_MISMATCH`, `PREV_HASH_MISMATCH`)
- Missing or non-contiguous sequences (`SEQUENCE_GAP`, `CHECKPOINT_COUNT_MISMATCH`)
- Invalid checkpoint signatures (`CHECKPOINT_SIGNATURE_INVALID`)

Export/SIEM packaging is **RAI-WP12** (see [SIEM_EXPORT.md](SIEM_EXPORT.md)). This package does not claim regulatory certification.
