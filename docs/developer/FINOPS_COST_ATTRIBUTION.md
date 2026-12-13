# FinOps cost attribution (RAI-WP25)

RaiCentral Core attributes AI spend across **model**, **agent**, **AI system**,
**trajectory**, and **tenant** dimensions. Costs carry explicit **pricing
states**, feed **budget pressure**, surface **alerts**, and expose a
**reconciliation** view so totals can be verified.

Edition: **Core** (no premium license). Enterprise forecasting / invoice / ERP
is out of scope (RAI-WP46). SaaS subscription billing is RAI-WP51.

## Write path

Governed execution (gateway / SDK / RuntimeEnforcement) settles usage through
`FinOpsService.settle` and records a metering span via
`RuntimeMeteringService.record_span`. When a WP39 tenant is bound
(`get_bound_tenant_id()`), new reservations, settlements, and spans stamp
`tenant_id`. Legacy rows may be NULL (unattributed).

## Cost states

| State | Meaning |
|---|---|
| `BILLED` | Authoritative monetary amount (provider billing / billed sources) |
| `METERED` | Usage-priced from tokens × catalog (or equivalent) |
| `ESTIMATED` | Pre-execution or catalog estimate |
| `UNAVAILABLE` | No trustworthy amount — **never treated as $0** |
| `MIXED` | Aggregate across multiple known states |

Dashboard `total_cost` sums only known states. FinOps and Reports share
`finops/cost_expr.py` so figures reconcile.

## Read APIs

| Endpoint | Purpose |
|---|---|
| `GET /v1/finops/dashboard` | Period totals, coverage, budget pressure |
| `GET /v1/finops/breakdown?dimension=` | Rollups: `model`, `agent`, `ai_system`, `tenant`, `trajectory`, … |
| `GET /v1/finops/tenants` | Tenant dimension breakdown (`tenant_id`) |
| `GET /v1/finops/trajectories` | Trajectory cost explorer |
| `GET /v1/finops/budgets` | Read-only budget window health / projection |
| `GET /v1/finops/alerts` | Budget WARNING / EXCEEDED pressure alerts |
| `GET /v1/finops/reconciliation` | Dimension rollups + ledger deltas vs dashboard |

All read endpoints require `finops:read`. Callers bound to a tenant cannot
query another `tenant_id` (403).

## Alerts

`GET /v1/finops/alerts` projects `RuntimeBudgetCheck` rows in `WARNING` or
`EXCEEDED` status. Alerts are **observational** — FinOps never auto-changes
policies from them. Budget configuration remains under Risk (`/risk/budgets`).

## Reconciliation

`GET /v1/finops/reconciliation` compares:

1. Dashboard known-cost
2. Sums of model / agent / system / tenant / trajectory breakdowns
3. Settlement ledger amounts linked to spans vs ledger-only settlements

Legitimate differences (ledger-only settlements, UNAVAILABLE spans, mixed
currency) are explained in the response. Mixed-currency windows are not forced
into a single reconciled number.

## Security

- Server-side permission checks; fail closed on missing `finops:read`
- Tenant filter defaults to the bound tenant when present
- Cross-tenant FinOps reads denied
- No premium gate on Core cost attribution
