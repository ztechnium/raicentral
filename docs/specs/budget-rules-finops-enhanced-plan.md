# Budget Rules, Runtime Enforcement & FinOps: Enhanced Implementation Plan

**Baseline:** HEAD `dc21e2d3f6dba2d615b3b99e51580315d7deb2b9` (branch `feat/closed-loop-version-risk-governance`; 94 Alembic revisions; the original review snapshot was `40f6ee7`).
**Supersedes:** the earlier "plan (6)" draft. It keeps that draft's goals and acceptance IDs (M/S/E/R/W/A/F/U/I) and adds what was verified in code, the gaps the draft missed, decisions it left open, and a build order with exit gates.
**Goal:** Every budget rule is measurable and correctly enforced before a governed side effect. It is settled accurately afterwards and explainable from UI → FinOps → evidence.

---

## 0. How to use this plan

1. §1 is the verified ground truth (reproduce each item with a failing test **before** fixing it).
2. §2 lists decisions already made, so the implementer does not re-litigate them.
3. §3–§9 are work packages, each with files to touch and a testable exit gate.
4. §10 maps each work package to PRs. §11 is the acceptance matrix, with the draft's IDs plus new ones.

Do not reimplement working foundations: hierarchical resolution, row-locked windows, the unique constraint `uq_budget_window_scope_start`, the effect precedence, check evidence rows, and the FinOps confidence model all stay.

---

## 1. Verified findings against HEAD

Files: `src/rai_gateway/risk_intelligence/{budgets,budget_scope,domain,service,api}.py`, `models/risk_intelligence.py`, `runtime_enforcement/service.py`.

| # | Finding (verified) | Location | Severity |
|---|---|---|---|
| V1 | `_resolve_increment` returns `1.0` for both `ACTION_COUNT` and `TOOL_COUNT` with no operation-kind check. Model calls count as tools. | budgets.py:638 | P0 |
| V2 | `_check_one` sets `decision="BLOCK"` whenever `projected > limit`, regardless of `effect_on_exceed`. When `decision == BLOCK`, neither usage nor a reservation is recorded. A MONITOR budget or an approved overage therefore **stops counting at the cap**, and actual overrun is invisible. | budgets.py:745, 756, 793 | P0 |
| V3 | `check_and_consume` loops budgets and commits usage (`commit_usage=True`) inside the loop. If budget B denies after budget A committed, **A keeps phantom usage**. Only reservations are released on deny, and only by `idempotency_key`. | budgets.py:358–442 | P0 |
| V4 | Reservations are released and reconciled by a single caller-level `idempotency_key` (the runtime passes `request.correlation_id`). Uniqueness is `(budget_id, idempotency_key)`, so one key addresses every sibling reservation across budgets. The draft calls this an "untrusted global key"; it is confirmed. | budgets.py:469, 552; runtime_enforcement/service.py:338 | P0 |
| V5 | `reconcile_reservations` **releases** a hold when the metered value is missing (`unavailable_metered`). The draft requires conservative accounting and a pending/unknown state, so this is the opposite of the target. Settlement only runs for COST/TOKEN. | budgets.py:497–510 | P0 |
| V6 | ACTION_COUNT, TOOL_COUNT and AMOUNT never reserve. They are consumed at check time, even if a later control (policy, approval, authority) denies the action. Only COST/TOKEN reserve. | budgets.py:400–410 | P0 |
| V7 | All quantities are `Float` (`limit_value`, `usage_value`, `reserved_value`, `usage_before`, `projected_usage`, …). There is no `currency_code` column on any budget table, and no currency anywhere in the budget module. | models/risk_intelligence.py:362, 403 | P0 |
| V8 | `float(raw)` parses amounts, so `"NaN"`, `"Infinity"` and negative values pass through. A negative AMOUNT lowers usage, and NaN poisons the comparison. `amount_parameter_path` is not validated against the tool schema. | budgets.py:644 | P0 |
| V9 | `budget_scope.py:185` truncates candidates with `q.limit(500).all()` before filtering, so a mandatory budget can be silently dropped. | budget_scope.py:185 | P0 |
| V10 | Only a `warning_threshold` (single float) exists. There is no multi-threshold, no threshold-crossing dedup, and the status is recomputed per call. | model :364 | P1 |
| V11 | `window_seconds` is the only window model. The window start comes from `_floor_window_start` (epoch-aligned). There is no calendar, rolling or lifetime type, and no timezone. | budgets.py:688 | P1 |
| V12 | Reservation TTL is hard-coded to 24h and there is no expiry sweeper reference in the budget module. There is no durable ledger beyond window aggregates, so rolling windows are impossible without a new table. | budgets.py:784 | P1 |
| V13 | `check_budgets` projects evidence events only for WARNING/EXCEEDED, and per request. It has no dedup, so threshold alerts would spam. | service.py:711–735 | P1 |
| V14 | Runtime has a distinct `require_approval` budget flag (runtime_enforcement/service.py:716), but the overlay carries no override envelope. The approval is a generic approval, not a bounded budget exception. | runtime_enforcement/service.py:716–781 | P0 |
| V15 | `RuntimeBudgetCheck` rows carry `enforcement_receipt_id`, `metering_span_id` and `reconciliation_status`, but nothing in the reviewed path guarantees they are populated. UI "enforced" evidence needs them. | model :444 | P1 |

**Consequence for the draft's assumptions:** V3/V6 mean the "all-or-none dispatch" requirement is currently *violated*, not merely unverified. V5 contradicts the stated uncertain-measurement rule. V7 means WP3 needs a data migration rather than only a UI field.

---

## 2. Decisions fixed up front

These were open in the draft. Defaults below are chosen to avoid weakening any live control.

1. **Numeric type:** move all budget quantities to `Numeric(38,12)` (SQLAlchemy `Numeric` / Python `Decimal`). One migration; the mapping from existing `Float` values uses `round(x, 12)`. Counts are stored as the same type with integer validation at the API.
2. **Count semantics (resolves the draft's "commit once at dispatch"):**
   - Admission = **reserve** (`RESERVED`) against every applicable budget in one transaction.
   - Commit happens at the **first of**: (a) the execution report, (b) the gateway/runtime dispatch marker, (c) hold expiry for authorization-only SDK paths.
   - Authorization-only paths with no dispatch proof commit conservatively at expiry (**counted, labelled `UNCONFIRMED_DISPATCH`**) and are never refunded without durable no-dispatch proof.
   - Pre-dispatch deny/cancel releases the hold.
3. **Operation identity:** introduce `BudgetOperation(kind ∈ {MODEL_CALL, TOOL_CALL, OTHER_GOVERNED}, logical_operation_id, attempt_id)`. `kind` is derived server-side from the registered resource (catalog tool vs model), never from a client flag.
4. **Settlement addressing:** reservations are keyed `(org/instance, budget_id, window_id, logical_operation_id, attempt_id)`. `reconcile`/`release` take reservation IDs or `(logical_operation_id, attempt_id)` and never a bare correlation key.
5. **MONITOR / approved overage:** threshold exceedance is separated from final effect. `decision` takes values `ALLOW | ALLOW_FLAGGED | HOLD | DENY | SUSPEND`. A MONITOR budget at cap returns `ALLOW_FLAGGED` and **still reserves and commits**.
6. **Currency:** `currency_code` (ISO 4217, upper-case) is required for AMOUNT and COST and forbidden for the other metrics. No FX. Legacy rows get `currency_code = NULL` and `currency_state = LEGACY_UNSPECIFIED` (§5).
7. **Windows:** all-new window types sit behind a feature flag (`budget_windows_v2`) until the migration and ledger backfill report ready. Existing `window_seconds` rules are stamped `FIXED` and are unchanged.
8. **Ledger:** add one append-only `runtime_budget_ledger_entries` table as the single source for rolling windows, FinOps reconciliation and audit. Window rows become a cache derived from the ledger and verified by a reconciliation job. There is **no second spend ledger**: FinOps spans stay canonical for cost, and the budget ledger links to them by `metering_span_id`.
9. **Approval:** reuse the existing approval engine. Add a `budget_override_envelope` to the approval request payload (§7). Do not fork approvals.
10. **Fail-closed rule:** any internal failure while evaluating a MANDATORY budget denies with `BUDGET_CONTROL_ERROR`. BEST_EFFORT skips and records a visible coverage gap.

---

## 3. WP1 — Scope and metric correctness (P0)

### Work
- **BudgetOperation + typed `BudgetEvaluationContext`** (`budget_scope.py:16`): add `operation_kind`, `logical_operation_id`, `attempt_id`, `currency_code`. Remove the string-guessing paths.
- **Metric applicability** in a new `measure.py` returning a tri-state per budget:
  `Measured(value, source, confidence) | NotApplicable | Unavailable(reason)`.
  - TOOL_COUNT on a non-TOOL_CALL → `NotApplicable` (no check row; coverage shows "not applicable").
  - TOKEN_USAGE/COST on a non-model op → `NotApplicable`; on a model op without an estimate → `Unavailable`.
  - A measured `0` is valid. It is never conflated with `Unavailable`.
- **Candidate resolution without cap** (`budget_scope.py:185`): replace `q.limit(500).all()` with keyset-paged full resolution, index-supported by `(enabled, scope_type, ai_system_id)` and `(metric)`. Add a hard resource ceiling (default 2,000 applicable budgets per op). Exceeding it → `BUDGET_RESOLUTION_LIMIT` and **deny if any candidate could be MANDATORY**, else record the gap. Never silent.
- **Amount extraction:** `Decimal` parsing; reject non-finite, negative, wrong type, more than 12 fractional digits. Validate `amount_parameter_path` and `currency_path` against the registered tool's input schema at **save time** and at runtime. Nested path (`refund.amount`) is supported.
- **Scope rules:**
  - Organization-wide → `ORGANIZATION` (shared pool). The form must not default to an `AI_SYSTEM` with null id.
  - Specific scope with blank target → `PER_MEMBER`, with its own counter per record. Store this as an explicit `target_mode ∈ {SHARED, PER_MEMBER}` instead of inferring it from a null `scope_id`.
  - Reject scope+filter combinations that cannot match (e.g. tool filter on a pure ACTION metric with no tool kind).
- **MCP_SERVER:** enable only if the context path populates `mcp_server_id` end to end (it already exists on `check_and_consume`). Otherwise leave it hidden in the UI.
- **Filters:** `resource_filter` holds canonical IDs plus normalized names, composed with strict AND. Tool match uses `tool_id`; a missing `tool_id` on a tool-filtered budget is a coverage error, not a match.

### Exit gate
M01–M04, S01–S05 pass, plus **new S06** (`PER_MEMBER` vs `SHARED` counters diverge correctly). A test with 501+ candidates proves the 501st MANDATORY budget is still enforced.

---

## 4. WP2 — Atomic admission, reserve and settle (P0)

### Structure
Split `check_and_consume` into three calls with a stable result object:

```
evaluate(ctx, op, measurements, mode=PREVIEW|ADMIT) -> Evaluation   # pure: no writes in PREVIEW
admit(evaluation)  -> Admission    # one tx: lock windows in sorted order, re-check, reserve on ALL
settle(reservation_ids, actuals)   -> SettlementResult   # idempotent per reservation
release(reservation_ids, reason)   -> idempotent
```

### Atomic admission algorithm
1. Resolve all applicable budgets (full set, WP1).
2. Compute measurements (tri-state).
3. Sort `(budget_id, scope_id, window_start)`; `SELECT … FOR UPDATE` each window, creating missing ones via `INSERT … ON CONFLICT DO NOTHING` followed by re-select. This replaces the try/except around `begin_nested`.
4. Compute `projected = used + reserved + increment` per window and apply `limit` with `projected > limit` meaning exceeded and `==` meaning at-capacity (allowed).
5. Derive the strongest effect across budgets and other controls (SUSPEND > DENY > REQUIRE_APPROVAL > MONITOR).
6. If the result is DENY/SUSPEND/HOLD: **write no reservation and no usage**, and write only check rows (evidence).
7. Otherwise insert reservations for **every** budget (including count and amount metrics) within the same transaction.
8. Commit once. A deadlock/serialization error retries a bounded number of times, then fails closed for MANDATORY.

This directly fixes V2, V3, V6.

### Settlement and recovery
- Reservation states: `RESERVED → COMMITTED(dispatch) → SETTLED | PENDING_RECONCILIATION → SETTLED | WRITTEN_OFF`; and `RESERVED → RELEASED` (safe only before dispatch).
- Missing actual measurement **does not release**: the reservation moves to `PENDING_RECONCILIATION`, keeps counting at the reserved value (conservative), alerts after TTL, and is resolved by an audited manual correction. This reverses V5.
- Actual > reserved: settle the actual, record `variance` and `overrun`, mark the window EXCEEDED, alert, and deny future requests per effect. The billed cost is not undone.
- Settle exactly once: unique `(reservation_id, settlement_seq=1)` plus a row lock; duplicate settlements return the prior result (R07). Late settlement is attributed to the **original** window.
- Sweeper job (existing worker framework): expire stale `RESERVED` only if safe (no dispatch marker); otherwise move to `PENDING_RECONCILIATION`. Idempotent and multi-worker safe (`FOR UPDATE SKIP LOCKED`).

### Idempotency
Retry with the same `logical_operation_id` and the same digest returns the existing admission. The same key with a different digest returns `409 BUDGET_IDEMPOTENCY_CONFLICT`. A new `attempt_id` under the same logical operation adds actual tokens/cost but not another logical count.

### Estimation
COST/TOKEN reserve from the trusted estimator using the request `max_tokens` cap and the catalog price version. If a MANDATORY hard limit has no safe upper bound, deny with a clear reason. If only an estimate exists, label the enforcement `ESTIMATE_DEPENDENT`.

### Suspension
Effect SUSPEND calls the existing emergency-control path for the runtime identity within the admission transaction boundary (or compensating, audited if cross-service). Window reset never reactivates. Reactivation requires an explicit authorized action (E08).

### Exit gate
R01–R08, E01–E04, E08–E09, with real PostgreSQL and a mock provider that counts invocations. DENY ⇒ downstream call count 0.

---

## 5. WP3 — Currency, precision and mandatory/best-effort (P0)

- Migration: `Float → Numeric(38,12)`, add `currency_code`, `currency_state ∈ {SET, LEGACY_UNSPECIFIED, NOT_APPLICABLE}`, `amount_currency_path`, and `enforcement_mode` retained.
- Legacy AMOUNT/COST rules → `LEGACY_UNSPECIFIED`, **behavior unchanged** (enforced as today while compatibility mode is on) and flagged on the list/detail as "unverified currency". No USD assumption, and history is not relabelled.
- Activating a **new** MANDATORY financial budget without a currency, or without a validated source (trusted fixed currency or schema path), is rejected (422 `BUDGET_CURRENCY_REQUIRED`).
- Incoming currency ≠ rule currency: MANDATORY → deny `BUDGET_CURRENCY_MISMATCH`; BEST_EFFORT → skip with a visible check. Never sum across currencies. No FX.
- A currency-filtered rule covers only its currency. The list shows "other currencies not covered" so a rule never implies wider cover.
- Defaults: new blocking financial/token rules recommend MANDATORY with a readiness check. The user may choose BEST_EFFORT with a warning.
- Migration preview endpoint lists legacy rules, the proposed currency (blank by default), and the effect on live enforcement, and applies only through an audited action.

### Exit gate
M05, M06, and decimal-arithmetic tests (0, limit, 1e-9, repeated increments, negatives, NaN/Infinity, wrong currency).

---

## 6. WP4 — Windows, thresholds and alerts (P1)

### Window model
Add `window_type ∈ {FIXED, CALENDAR, ROLLING, LIFETIME}`, plus `calendar_unit ∈ {DAY, WEEK, MONTH}`, `timezone` (IANA), and `week_start` (default ISO Monday, documented).
- **FIXED:** unchanged (epoch-aligned). The UI labels "Fixed 30 days" distinctly from "Calendar month".
- **CALENDAR:** compute period `[start,end)` in local time, then convert to UTC instants. Test DST and leap year.
- **ROLLING:** sum the ledger entries where `occurred_at ∈ (now − span, now]` plus live reservations. It needs an index on `(budget_id, scope_id, occurred_at)`. It exposes `next_capacity_release_at`. Pruning only removes entries older than `span + retention` with no open reservation.
- **LIFETIME:** one window row, no end, adjustments only via audited ledger entries; edits/disable/re-enable never reset.
- Editing limit/window mid-period creates a new **revision** (`budget_revision` table: id, budget_id, revision, snapshot, actor, reason, effective_at). Usage carries across a limit-only edit. A window-type change starts a new window set and does **not** launder old usage (old windows are retained and linked).

### Thresholds
- `warning_thresholds` as a sorted unique list of percentages (default 50, 80, 100). The legacy `warning_threshold` maps to the `[legacy×100]` list.
- At-capacity (`== 100%`) is distinct from exceeded (`> 100%`).
- Table `runtime_budget_threshold_events` with unique `(budget_id, scope_id, window_key, threshold_pct)` → exactly one event per crossing across workers. For rolling/lifetime, re-arm when usage drops below `threshold − 5%` hysteresis (configurable).
- Delivery through the existing outbox/notification path, with persisted delivery state and retry. Payloads contain no secrets or transaction data.
- Reserved pressure and actual consumption are separate metrics (projected pressure can alert at 80% without claiming consumption).

### Projection
Projection is only produced for FIXED and CALENDAR windows with enough elapsed time and measurements, and states method and confidence. Rolling and lifetime show `unavailable_reason`.

### Exit gate
W01–W04, A01–A03.

---

## 7. WP5 — Budget approval and overruns (P0, coordinate with Approvals)

- On REQUIRE_APPROVAL, create a real pending approval request via the existing engine. The payload carries `budget_override_envelope`:
  `{budget_ids, revisions, window_keys, used, reserved, projected, limit, currency, exceeded_by, max_allowed_overage, action_digest, operation_id, expires_at}`.
- Approver role/plan and TTL come from new budget fields (`approval_role_id`/`approval_plan_ref`, `approval_ttl_seconds`). The effective obligation is the union with policy and risk requirements. No route configured → fail closed with remediation (`BUDGET_APPROVAL_ROUTE_MISSING`).
- Hold semantics: no reservation or consumption while pending. Denied, rejected, expired, cancelled → nothing charged.
- Resume: re-run `evaluate` with all controls. The override may relax **only** the specific budgets in the envelope and only up to `max_allowed_overage`. A parent DENY, SUSPEND, changed digest, changed budget revision or new obligation → deny or fresh approval. On success, `admit` records `ALLOW_FLAGGED` with `approval_id` and the original breach. Actual overage is counted (E06). The same approval cannot be reused (single-use) unless the bounded grant from the Approvals plan explicitly allows it, with a capped excess and currency (I04).
- UI: approval detail links to the budget, amount, limit and overage, role progress and resume state. No success is shown until execution evidence exists.

### Exit gate
E05–E07, I04, Scenario B.

---

## 8. WP6 — API contract (additive)

| Endpoint | Purpose | Notes |
|---|---|---|
| `POST /risk/budgets`, `PATCH /risk/budgets/{id}` | create/edit | New fields: `currency_code`, `amount_currency_path`, `window_type/spec/timezone`, `warning_thresholds`, `target_mode`, `approval_*`, `enforcement_mode`. Returns `revision`. |
| `POST /risk/budgets/preview` | read-only dry-run | Uses `evaluate(mode=PREVIEW)`. **No writes**: no windows created, no checks persisted, no alerts, no approvals. Returns applicable controls, headroom, decision, readiness, coverage, and a sample record for PER_MEMBER. |
| `GET /risk/budgets` | list | Server pagination with `total`. Filters: system, agent, scope, metric, provider, environment, status, currency. |
| `GET /risk/budgets/{id}` | detail | Windows, reservations, variance, threshold events, approvals, checks. |
| `GET /risk/budgets/{id}/revisions` | history | Revision snapshots and actor. |
| `POST /risk/budgets/migration-preview`, `…/migration-apply` | legacy currency migration | Audited. |
| `POST /risk/budget-reservations/{id}/reconcile` | manual correction | Permissioned and audited. Positive adjustments and reversals are separate entry types, never negative increments. |

- Stable error codes: `BUDGET_CURRENCY_REQUIRED`, `BUDGET_CURRENCY_MISMATCH`, `BUDGET_MEASUREMENT_UNAVAILABLE`, `BUDGET_CONTROL_ERROR`, `BUDGET_RESOLUTION_LIMIT`, `BUDGET_IDEMPOTENCY_CONFLICT`, `BUDGET_APPROVAL_ROUTE_MISSING`.
- SDK/gateway error shapes are unchanged. New reasons are additive in the decision receipt.
- Actor and authorization always come from the authenticated session, never the request body.

---

## 9. WP7 — UI and FinOps

### Spend Controls (`control-plane-ui/app/(app)/risk/budgets/page.tsx`)
Stepper: (1) name & scope with `SHARED`/`PER_MEMBER` explainer and inherited rules; (2) metric with metric-specific fields (AMOUNT → tool + amount/currency path; COST → currency; TOOL_COUNT → optional tool; TOKEN → model/provider); (3) filters with AND explanation and coverage warnings; (4) limit and window with currency-aware input and exact reset preview (UTC and local); (5) effect, measurement mode, thresholds, approval role/TTL, suspension confirmation; (6) **Effective Budgets preview before save** (server dry-run); (7) save/edit/disable with impact preview and revision history. Do not render any field the backend does not persist; the form must reopen with all values.

### List/detail
Columns per the draft, plus **separate status badges**: Configured · Active · Evaluated · **Enforced with evidence** · Observed-only · Measurement unavailable · No data. "Enforced with evidence" requires a DENY/HOLD check linked to a receipt where the downstream count was not incremented. A mere evaluation is shown as "Evaluated".
Negative headroom is shown as overrun (bars cap visually, numbers show the true excess). Rolling → "next release at", lifetime → "no reset".

### FinOps (`finops/{budget_health,reporting,cost_expr}.py`, `docs/finops-metric-dictionary.md`)
- Budget health reads the **canonical contract** (list/detail above) rather than re-deriving; one store.
- Aggregate **per (metric, currency)**; never sum across metrics/currencies or parent+child overlaps into spend totals.
- Show actual, estimated, reserved and billed as separate series; reserved never enters billed. Reconcile with spans by `metering_span_id`; ledger-only exceptions listed explicitly.
- Add: variance, overrun, approved overage, prevented ESTIMATED spend (labelled not savings), threshold timeline.
- Update the dictionary: define "enforced" as above, add currency, window type, reservation and legitimate differences between budget counters and span counts.
- Reports/export read the same service, so the same filters give the same totals (F05).

### Exit gate
U01–U06, F01–F05, Scenarios A–E with screenshots.

---

## 10. PR sequencing and gates

| PR | Content | Merge gate |
|---|---|---|
| **PR0** (1 day) | Failing repro tests for V1–V9 on HEAD; Postgres test fixture; fake provider/tool that counts calls; controlled clock; baseline benchmark (1 vs 50 budgets, concurrent) | Tests fail for the right reasons, baseline p50/p95/p99 recorded |
| **PR1** | WP1 + Decimal migration + `currency_code` columns + legacy-state stamp | M01–M06, S01–S06 green; migration has a rollback and a precision test |
| **PR2** | WP2: evaluate/admit/settle/release, ledger table, reservation states, idempotency | R01–R08, E01–E04, E09 on Postgres; benchmark within agreed budget |
| **PR3** | WP5 approval envelope + suspension + audit | E05–E08, I04, Scenario B |
| **PR4** | WP4 windows/thresholds/alerts behind `budget_windows_v2` | W01–W04, A01–A03 |
| **PR5** | WP6/WP7 API + UI + FinOps + docs dictionary | U/F/I tests, Scenarios A–E in staging |
| **PR6** | Perf/security/migration rehearsal, runbook, rollback | Release checklist signed |

Each PR is additive and ships behind its flag where behavior changes. Where an existing live rule would change behavior (V2 MONITOR now keeps counting, V5 no longer releases on missing metering), call it out in `CHANGELOG.md` and the migration notes.

---

## 11. Acceptance matrix

Keep M01–I04 from the draft unchanged (in §10 of the original). Add:

| ID | Scenario | Expected |
|---|---|---|
| S06 | SHARED vs PER_MEMBER target mode | Shared pool for all members vs independent counter per member |
| V-REG | Each of V1–V9 as a regression test | Fails on HEAD `dc21e2d`, passes after its PR |
| E10 | Budget A allows, budget B denies | A's usage and reservation unchanged (V3 regression) |
| R09 | Missing metered usage at settlement | Reservation → `PENDING_RECONCILIATION`, still counted, alert after TTL (V5 regression) |
| R10 | Two sibling budgets, same correlation id | Settling one reservation never touches the other (V4 regression) |
| W05 | Window-type edit mid-period | Old usage retained and linked; no laundering |
| A04 | Rolling window threshold re-arm | One event per crossing, re-armed by hysteresis |
| P01 | Benchmark 1 vs 50 budgets, 100 concurrent | p95 latency regression ≤ agreed bound; lock wait recorded; no deadlock |

Runner commands remain as in the draft. They are confirmed to exist: `tests/risk_intelligence/{test_budgets_and_anomaly,test_hierarchical_budgets,test_budget_scope_options}.py`, `tests/finops/{test_finops_wp25,test_finops_reporting}.py`. The draft's `tests/sdk/test_audit_p0_security.py` was not re-verified here, so confirm its path. Use real PostgreSQL for concurrency (R01, R02, P01).

---

## 12. Definition of done

- Every V-item has a failing-then-passing regression test, and every PR has its gate evidence.
- DENY/HOLD/SUSPEND show downstream call count 0. ALLOW, MONITOR and approved overage show count 1 with the actual usage recorded.
- No concurrent oversubscription (R01). No phantom usage after any denial (E10).
- Currency is explicit and never mixed or guessed. Legacy rules are flagged, not silently converted.
- UI states are honest: evaluated ≠ enforced, unavailable ≠ zero, estimated ≠ billed.
- FinOps, reports and export reconcile per (metric, currency).
- Final report lists commit SHA, migrations, API/SDK compatibility, permission matrix, integration coverage (Python SDK, TS SDK, Provider Gateway, IDE hooks, framework integrations: preventive vs observe-only), test and benchmark output, staging screenshots/trace IDs, known limitations, and rollout/rollback steps.
- No unrelated policy/authority/approval architecture or tenant-isolation change, and no production external effects.

## 13. Known limitations to state honestly

- Authorization-only SDK/hook paths cannot prove dispatch. Counts there are conservative and labelled `UNCONFIRMED_DISPATCH`.
- Estimate-based COST/TOKEN limits are not absolute caps if the provider can exceed the estimate; overruns are reconciled, not prevented.
- No FX conversion. Mixed-currency organizations see separate totals.
- Uninstrumented or direct-to-provider calls are observed at best, never controlled.

## 14. Implementation status

| Item | Status | Evidence |
|---|---|---|
| V1 TOOL_COUNT semantics, V2 MONITOR keeps counting, V3 all-or-none admission, V5 pending reconciliation, V8 measurement validation, V9 candidate cap | Done | `tests/risk_intelligence/test_budget_enforcement_regressions.py` |
| WP3 currency columns, legacy flagging, mismatch handling | Done | same file; migration `b9c0d1e2f3a4` |
| Decimal quantities (`NUMERIC(38,12)`), ceiling rounding of increments | Done | `test_budget_ledger.py`, `test_budget_decimal_migration.py`; migration `d4b7e1c0a9f3` |
| Append-only ledger (`runtime_budget_ledger_entries`), window verification, opening-balance backfill | Done | same; `BudgetService.verify_window`, `list_ledger` |
| V4 reservation addressing by id / logical operation + attempt; bare key rejected | Done | `test_reservations_are_addressed_individually`, `test_attempts_of_one_logical_operation_settle_independently` |
| Exactly-once settlement/release (row lock + unique terminal ledger entry) | Done | `test_settlement_is_exactly_once` |
| Logical-operation replay + digest conflict (`BudgetIdempotencyConflict`) | Done at service level | `test_logical_operation_replay_counts_once_and_conflict_is_rejected` |
| Audited correction of pending reservations | Done at service level | `correct_pending_reservation` (no HTTP endpoint yet) |
| Concurrency on PostgreSQL (40 callers / cap 10; parent+child; cost reservations) | Done | `test_budget_ledger.py` |
| Runtime passes `logical_operation_id` (client idempotency key) / `attempt_id` / action digest; digest conflict denies as `DUPLICATE_RUNTIME_ACTION` with zero downstream calls | Done | `tests/runtime_enforcement/test_budget_runtime_wiring.py` |
| Runtime settles by the exact reservation ids recorded on the receipt (legacy logical-operation fallback) | Done | `test_receipt_settles_only_its_own_reservations` |
| Denied actions never reach downstream; amount/currency/invalid-amount enforcement through the real runtime with a counting fake | Done | `test_denied_actions_never_reach_downstream`, `test_amount_budget_blocks_second_refund_and_mismatched_currency` |
| Expiry sweeper (stale holds -> `PENDING_RECONCILIATION`, still counted, `SKIP LOCKED`) | Done at service + HTTP; **not scheduled** | `expire_stale_reservations`, `POST /v1/risk/budget-reservations/expire` |
| Endpoints: ledger, ledger verify, reservation list, audited correction (actor from session), expire | Done | `tests/risk_intelligence/test_budget_ledger_api.py` |
| Release of holds when a later control (policy/approval) denies an already budget-admitted action | **Not done** (pre-existing leak: such holds stay counted until the sweeper moves them to PENDING and an officer corrects them) | |
| WP4 window types FIXED / CALENDAR (DAY, ISO WEEK, MONTH + IANA tz) / ROLLING / LIFETIME, `[start,end)` boundaries, DST + leap year, no-laundering guard on period edits, feature flag | Done | `test_budget_windows_math.py`, `test_budget_windows.py` (W01-W04) |
| WP4 thresholds: sorted/unique validation, one event per window+threshold (DB-enforced), at-capacity vs exceeded, reserved pressure, rolling/lifetime re-arm, persisted delivery with bounded retry | Done | `test_budget_windows.py` (A01, A02, A04) |
| API: `window_type` / `calendar_unit` / `timezone` / `warning_thresholds`, threshold-event list + retry, 422 with stable codes | Done | `test_budget_ledger_api.py` |
| FinOps health reads derived rolling usage; no projection for rolling/lifetime | Done (health + reporting utilization) | `test_rolling_health_uses_derived_usage_and_declines_to_project` |
| Notification fan-out to external channels (email/webhook/Slack) from threshold events | **Not done**: events are projected to the evidence stream only | |
| Per-check evidence events (`BUDGET_WARNING`/`BUDGET_EXCEEDED` on every WARNING/EXCEEDED check) | Unchanged; threshold events are the deduplicated stream | |
| Approval override (E05–E07, I04, Scenario B) | **Done** (`test_budget_approval_override.py`). A REQUIRE_APPROVAL breach opens a real approval through the existing engine with a `budget_override_envelope` (budget ids, revisions, window keys, used/reserved/projected/limit, currency, exceeded_by, cap, digest, operation id, expiry) and one stage per budget `approval_role`; TTL from `approval_ttl_seconds`. Hold consumes nothing. On resume every control is re-evaluated; the approval relaxes only enveloped budgets with unchanged revision and window and an overage within the cap (`max_allowed_overage`, default = the approved overage); admitted as `ALLOW_FLAGGED`, overage counted, approval consumed once. No approver role: `BUDGET_APPROVAL_ROUTE_MISSING` (deny). A generic approval of the same action never releases a budget hold. | `approval_plan_ref` not implemented (role only). |
| Preview endpoint (A03) | **Done**: `POST /v1/risk/budgets/preview` (`risk:read`), pure read, no window/check/ledger/event/approval writes | No PER_MEMBER sample record (no such scope type exists yet) |
| Risk-signal creation from MONITOR/threshold events, UI, FinOps pages/reports, benchmark | **Not done** | |

Known limits of this slice: API payloads expose quantities as JSON floats (the database is exact); `OPENING_BALANCE` is a single labelled entry per non-empty window, not reconstructed history.
