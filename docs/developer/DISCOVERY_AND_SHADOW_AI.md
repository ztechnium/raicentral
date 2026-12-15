# Basic discovery and shadow AI (RAI-WP38)

Core operators can maintain an SDK/manual inventory of discovered AI assets and
run a **bypass discovery scan** over observed network egress, producing findings
with explicit **coverage limits**.

This is discovery evidence for operators — not continuous enterprise discovery
(WP55) and not a certification claim.

## APIs

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/discovery/inventory` | List discovered assets |
| `POST` | `/v1/discovery/inventory` | Upsert MANUAL or SDK inventory item |
| `GET` | `/v1/discovery/inventory/{id}` | Get one item |
| `GET` | `/v1/discovery/findings` | List discovery findings |
| `POST` | `/v1/discovery/bypass-scan` | Scan bypass events → inventory + findings |

Coverage caps (request + absolute):

- `max_inventory` default 100 (absolute 500)
- `max_findings` default 50 (absolute 200)

When a scan hits a cap it returns `truncated: true`.

## Console

Risk → **Discovery** (`/risk/discovery`).

## Dependencies

Builds on WP04 bypass prevention and Step 7 observed-connection ingest (WP34
monitoring context for operational follow-up).
