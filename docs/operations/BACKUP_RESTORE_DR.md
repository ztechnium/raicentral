# Backup, restore, and disaster recovery

RaiCentral Community Edition is powered by Ztechnium. This note covers one instance: its database, optional object storage, secrets/keys, and evidence needed to recover enforceable governance after host or volume loss.

Automated helpers live under `scripts/disaster_recovery/`. Compose-oriented walkthroughs also appear in [Docker deployment](../deployment/docker.md).

## Scope

Protect together:

| Asset | Why it matters | Where it lives |
|-------|----------------|----------------|
| PostgreSQL | Registry, runtime identities, approvals, enforcement receipts, trajectories / evidence metadata, risk, assurance, governance, portfolio, SDK sessions | Primary DB volume |
| Onboarding originals | Source files referenced by DB metadata | `/var/lib/rai/onboarding-sources` (gateway volume) |
| Object storage | Artifact blobs when `OBJECT_STORAGE_BACKEND` is `s3`/`minio` | External bucket / MinIO volume |
| Encryption & signing keys | Decrypt webhook ciphertext; verify sessions | `EVIDENCE_ENCRYPTION_KEY` (+ optional `_PREVIOUS`), `JWT_SECRET_KEY` |
| Runtime credential material | Auth hashes only (`runtime_credentials.key_hash`); plaintext issued once | DB + operator secret store for re-issue if needed |
| Operator `.env` / secret manager | Compose and runtime configuration | Offline encrypted copy — never in the DB dump |

Evidence rows (for example `runtime_trajectories`, `evidence_events`, `enforcement_receipts`) are durable only if the database backup is consistent. Ciphertext in `webhook_endpoints.secret_ciphertext` is useless without the matching encryption key.

## RPO / RTO targets

| Tier | RPO | RTO | Notes |
|------|-----|-----|-------|
| Pilot | ≤ 24h | ≤ 4h | Nightly logical dump (`pg_dump --format=custom`) |
| Production | ≤ 1h | ≤ 1h | Continuous WAL archiving + hourly base backup |
| Regulated | ≤ 15m | ≤ 30m | Cross-region replica + regularly tested restore drill |

These are planning targets for operators. Community Edition ships logical dump tooling; WAL / replica setup is environment-specific.

## Quick path (scripts)

From the repository root, with Compose services defined and `.env` loaded into the shell:

```bash
set -a && source .env && set +a
./scripts/disaster_recovery/backup.sh ./backups/$(date -u +%Y%m%dT%H%M%SZ)
# After failure / rebuild:
./scripts/disaster_recovery/restore.sh ./backups/<stamp>
python scripts/disaster_recovery/verify_restore.py \
  --inventory ./backups/<stamp>/secrets-inventory.json \
  --require-env \
  --database-url "$DATABASE_URL"
```

`backup.sh` writes:

- `rai-db.dump` — custom-format PostgreSQL dump
- `rai-onboarding-sources.tar.gz` — when the gateway container is up
- `secrets-inventory.json` — **booleans only** (which required secrets were present in the shell); never secret values
- `MANIFEST.txt` — stamp and contents

`restore.sh` refuses to proceed when `--require-env` inventory checks fail (negative path: incomplete key inventory).

## Backup procedure (PostgreSQL)

```bash
# Logical dump (pilot)
pg_dump "$DATABASE_URL" --format=custom --file=rai-$(date -u +%Y%m%d).dump

# Or via Compose (see scripts/disaster_recovery/backup.sh)
docker compose exec -T postgres \
  pg_dump -U rai_user -d rai_gateway --format=custom > rai-db.dump
```

Stop the onboarding worker during dump when you also archive onboarding sources so files and DB metadata stay aligned.

## Restore procedure

1. Restore **keys first** (`.env` / secret manager): at minimum `EVIDENCE_ENCRYPTION_KEY`, `JWT_SECRET_KEY`, and `DATABASE_URL`. If you rotated encryption keys, also restore `EVIDENCE_ENCRYPTION_KEY_PREVIOUS`.
2. Recreate an empty database and `pg_restore` the dump (or run `restore.sh`).
3. Restore onboarding sources / object storage if used.
4. Start services and confirm `/ready`.
5. Run `verify_restore.py` and a governance smoke check (identity authenticate → authorize a known tool action).

Negative path: restoring the database without `EVIDENCE_ENCRYPTION_KEY` leaves webhook secrets unreadable; delivery falls back insecurely or fails. Treat missing keys as a failed drill.

## Keys and evidence checklist

Before declaring a drill successful:

- [ ] `runtime_trajectories` (or other evidence tables) row counts match pre-failure sample
- [ ] `enforcement_receipts` sample decision still present
- [ ] `runtime_credentials.key_hash` rows present for active identities
- [ ] `webhook_endpoints.secret_ciphertext` decrypts with current (or previous) encryption key
- [ ] Secrets inventory required entries are `true` and env is loaded
- [ ] Wrong / missing encryption key **fails** decrypt (expected negative path)

## Object storage

When using S3/MinIO, version the bucket and back up bucket configuration separately from PostgreSQL. DB rows that point at missing objects are not a complete restore.

## Redis

Redis is cache / queue state. Do not treat it as the system of record for governance evidence. After restore, allow workers to rebuild transient state.

## Testing

Automated coverage for this runbook lives in `tests/operations/test_disaster_recovery_wp05.py` (logical dump→restore of evidence and key material, wrong-key decrypt failure, incomplete inventory rejection).

Operator drill (manual):

```bash
make dr-drill   # documents the preferred drill invocation; see Makefile
```
