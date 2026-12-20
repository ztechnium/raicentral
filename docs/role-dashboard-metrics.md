# Role dashboards: metric dictionary and access matrix

Every KPI shown on a home dashboard, with its definition, source, scope, time basis and
treatment of missing data. A value that cannot be defended is shown as **Unavailable**
with a reason. Zero, unknown, estimated, partial and forbidden are always distinct.

Time basis: **Period** metrics use one UTC `[start, end)` window shared by every widget on
the page (24h / 7d / 30d). **Current** metrics are snapshots and ignore the period.

## Organization Admin
Reuses the existing overview (`organization-admin-dashboard.tsx`): portfolio, risk report,
FinOps and attention queue. Fixed in this change: no USD fallback, per-system spend uses
`formatAmount` (mixed or unknown currency is labelled, never "USD").

## Financial Officer (`/v1/finops/*`, `finops:read`)
| ID | KPI | Definition | Time | Missing data |
|---|---|---|---|---|
| FIN-01 | Known measured spend | `totals.actual_cost` (= billed + metered). Estimates shown separately. | Period | null -> Unavailable; several currencies -> one currency at a time via a selector (most-observed first), never combined |
| FIN-02 | Budget exceptions | `summary.exceeded + summary.warning` of `/v1/finops/budgets`, listed separately. | Current window | error -> "…" and the queue is marked partial |
| FIN-03 | Cost per recorded trajectory | `avg_cost_per_trajectory` over `known_cost_trajectories` of `trajectories`. Not cost per business outcome. | Period | null -> Unavailable |
| FIN-04 | Cost coverage | `cost_coverage_pct` of `span_count` observed spans. | Period | null -> Unavailable |

Correction: the Reports economics tab summed `billed + metered + actual`, double counting.
It now uses `measuredSpend()` (`lib/dashboard/metrics.ts`): `actual_cost` alone, or the parts
only when `actual_cost` is absent. Test: billed 10, metered 5 -> 15.

## RAI Officer (`/v1/reports/{risk,summary,policies}`, `reports:read`)
| ID | KPI | Definition | Time |
|---|---|---|---|
| RAI-01 | Open critical + high findings | `critical_findings + high_findings`. Finding records, not unique incidents. | Current |
| RAI-02 | New findings | `new_findings`: created in the period. Not an open backlog. | Period |
| RAI-03 | Governed actions | `governed_actions.value`: receipts. Not evaluations or outcomes. | Period |
| RAI-04 | Policy intervention rate | `intervention_rate` over `evaluations` (denominator shown). | Period |

`reports:read` was added to the RAI officer role (DEC-05). It exposes aggregate report
payloads only; `reports:snapshot` is not granted. Needs security sign-off.

## Information Security Officer (`/v1/dashboard/security/summary`, `security:read`)
Sanitized projection: counts and system names only. No incident titles, descriptions, root
cause, containment, evidence references, credential keys or raw findings.
| ID | KPI | Definition | Status |
|---|---|---|---|
| SEC-01 | Open security incidents | Incidents with category in {SECURITY, DATA_EXPOSURE, UNAUTHORIZED_ACTION, TOOL_MISUSE} and status not RESOLVED/CLOSED. Distinct incident rows (one category each). | Current |
| SEC-02 | Open critical/high security findings | **Unavailable**: findings have no verified security category mapping (DEC-07). | Unavailable |
| SEC-03 | Observed gateway traffic share | `network_enforcement` `traffic_share`: connections classified as AI providers that used the gateway / all such connections. Aggregate counts only (no hostnames, providers or rows). UNKNOWN_AI is excluded and reported separately. | Period (24h/7d/30d) | nothing observed -> "No network telemetry" (not 0%) |
| SEC-04 | Credentials active past expiry | `RuntimeCredential` ACTIVE with `expires_at <= now`; status distribution alongside. | Current |

## Compliance Officer (`/v1/dashboard/compliance/summary`, `compliance:read`)
Grain: one record per (AI system, control requirement), latest assessment.
* Applicable = applicability REQUIRED. CONDITIONAL not resolved to REQUIRED, OPTIONAL and
  NOT_APPLICABLE are excluded and reported separately.
* Satisfied = SATISFIED and not past `valid_until` (past it -> `expired`, a gap).
* EXCEPTION_APPROVED is its own bucket; never counted as satisfied; not counted as a gap.
* Rate = satisfied / applicable; no applicable records -> unavailable (never 0% or 100%).
* Frameworks come from `ControlMapping`; one requirement mapped to several frameworks is
  counted in each, and once in the overall figure. Frameworks are never summed. Framework
  names reflect configured mappings only, not legal or regulatory compliance.
* Overdue reviews: open reviews (DRAFT, REQUESTED, IN_REVIEW) with `due_at` before now;
  due within 14 days reported separately; no due date reported separately. Periodic
  schedules are not counted (they create the reviews, so counting both would double count).
* CMP-ASSURE Valid assurance coverage: systems whose current assurance is effectively VALID / registered systems (same definition and queries as the Reports assurance view, a lapsed VALID counts as expired, no record means unassessed). Null with no registered systems.
* CMP-EVID Evidence references: among latest applicable SATISFIED assessments, the share whose `evidence_refs` is non-empty. This counts *recorded references only*; existence and sufficiency of the evidence are not evaluated, and it is not a requirement-to-evidence completeness claim.

## Business Owner and AI System Owner (`/v1/dashboard/{business,owner}/summary`)
Scope is derived server-side from the caller's own active memberships and the matching
accountability column. One aggregate request; no per-system calls.
| ID | KPI | Definition |
|---|---|---|
| BUS-01 / OWN-01 | My AI systems | Assigned systems, with lifecycle status split. |
| BUS-02 | Recorded executions | Trajectories started in the period. Not business success. |
| BUS-03 | Known cost | Per currency: measured (billed + metered) and estimated separately, unpriced spans counted. Currencies are never summed. |
| BUS-04 | My pending approvals | `/v1/approval-requests?view=needs_my_decision` (existing acting-membership and stage rules). |
| OWN-03 | Open critical/high findings | `RuntimeRiskFinding` not closed, severity CRITICAL/HIGH, assigned systems only. |
| OWN-04 | Open incidents | Not RESOLVED/CLOSED, assigned systems only. |
A system with no spans reads "No activity recorded"; zero assignments is an explicit empty
state, never an organization-wide fallback.

## Access matrix (enforced in `core/profile_guard.py`)
A caller holding BUSINESS_OWNER, FINANCIAL_OFFICER, INFORMATION_SECURITY_OFFICER or
COMPLIANCE_OFFICER reaches only the routes in `ROUTE_RULES`; every other route is 403.
Each rule names the permission some role of the caller must grant. Scope is per operation:
a role that does not grant the permission cannot widen it.

| Role | Permissions (default) | Routes reachable |
|---|---|---|
| Financial Officer | finops:read, finops:export | `/v1/finops/*` read + export; auth plumbing |
| Information Security Officer | security:read | `/v1/dashboard/security/*`; auth plumbing |
| Compliance Officer | control:read, governance_review:read, assurance:read, deployment_gate:read, exception:read, evidence_package:read, organization_governance:read, compliance:read | governance reviews/exceptions/control reads, `/v1/dashboard/compliance/summary`. Evidence packages and exports are **not** reachable until payload privacy is reviewed. |
| Business Owner | existing + reports:read, dashboard:business:read | registry reads, approvals, reports (per owned system), incidents, risk findings (per owned system), reviews, exceptions, control assessments, business summary; all scoped to assigned systems |
| AI System Owner | existing + dashboard:owner:read | unchanged legacy routes (not guarded) + owner summary |
Not reachable by these roles: portfolio, FinOps (except Financial), evidence, policies, SDK,
identities, audit, onboarding, organization/members, snapshots, exports, conversation reports.

## Known limitations
* Governance routes (`/v1/governance-*`, `/v1/incidents`, `/v1/pilots`, `/v1/portfolio/*`,
  evidence packages, compliance export) only check "has an active membership" for legacy
  roles. This predates this change; the guard protects the four profile roles only.
* Registry data (AISystem etc.) has no `tenant_id`; tenant isolation is per deployment and
  per membership. The guard is tenant-aware for memberships (X-Tenant-ID).
* `aggregate_spans` (trajectory economics) defaults a missing currency to USD.


## Metrics deliberately not implemented

* **Security finding classification (SEC-02).** `RuntimeRiskFinding.finding_type` and `category` are free-form
  (anomaly types, policy monitors, evidence/discovery enums); no closed, reviewed taxonomy marks a finding type as
  "security". Counting by a guessed list would present opinion as data. Needed: a product-owned mapping
  (finding_type -> security / not security) with tests, after which the widget can reuse `security_incident_posture`'s
  pattern. Until then the card shows Unavailable with the reason.
* **Requirement-to-evidence sufficiency.** Only the presence of references is measured (CMP-EVID).
