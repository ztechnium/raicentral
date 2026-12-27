# Scheduled maintenance

The runtime worker (`rai-worker runtime-events`, `rai-runtime-worker` in Docker Compose, `runtimeWorker` in Helm) does work that is due because time passed.

| Task | What it does | Default |
|---|---|---|
| Governance exceptions | Moves approved exceptions past `valid_until` to `EXPIRED` | On |
| Periodic reviews | Opens a review when an AI system's review date passes. Skips retired systems and systems with an open periodic review | On |
| Portfolio reports | Generates the report of each enabled schedule when it is due. Reports are stored in the app; nothing is emailed | On |
| Anomaly rules | Runs the rules in `GET /v1/risk/anomaly-rules` for AI systems with recent activity. Opens findings and draft recommendations; it never changes a policy | On |
| Prompt text purge | Removes stored prompt text past its retention date. The capture record stays | **Off** |
| Evidence purge | Deletes trajectories past their retention date, with their events, findings, relations and artifacts | **Off** |

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `MAINTENANCE_INTERVAL_SECONDS` | `300` | Time between passes |
| `ANOMALY_DETECTION_ENABLED` | `true` | Run the anomaly rules |
| `RETENTION_PURGE_ENABLED` | `false` | Run both purges |

Set them on the runtime worker. Some anomaly rules look at the last five minutes, so an interval above 300 seconds can miss short bursts.

## Before you enable purge

Deletion is permanent, and the first pass starts on everything that is already past its date. Evidence is kept 90 days from the last activity unless a trajectory has its own `retention_days`.

1. Put a legal hold on what you must keep. Held trajectories and their prompt text are never purged.
2. Check what is due with `GET /v1/prompt-capture/retention/eligible` and `GET /v1/evidence/retention/eligible`. The second list can include trajectories that were used again since; those are checked and kept.
3. Take a [backup](BACKUP_RESTORE_DR.md).

Each pass handles up to 100 trajectories and 100 prompts. Every deletion is recorded in the admin audit and sealed in the audit trail. Risk findings, interventions and sessions that referred to a deleted trajectory stay, without the link.

## Failures and several workers

A task that fails is logged and tried again on the next pass; the others still run. Workers share a database lock, so only one runs maintenance at a time. `rai-worker runtime-events --once` runs one pass and prints the counts.
