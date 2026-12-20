# Role-based home dashboards: implementation audit

Base commit: `1782cd131547930aa6ebc2f681f160f1da0e3b76` (main). Branch: `feat/role-based-home-dashboards`.

## Status

Base commit `1782cd131547930aa6ebc2f681f160f1da0e3b76`. Authorization foundation committed in
`905a83a`; dashboards and the UI follow in the next commit. See `docs/role-dashboard-metrics.md`
for the metric dictionary and access matrix.

## Endpoint audit (Business Owner and the dashboard roles)

631 API routes were inventoried by introspecting the FastAPI dependency tree (declared
permissions) and reading the handlers that check permissions in code.

* 139 routes declare a permission that the Business Owner role holds. They include org-wide
  reads (`/v1/risk/*`, `/v1/evidence/*`, `/v1/policies/*`, `/v1/sdk/*`, identities, evaluations).
* Governance (69 routes), portfolio (23) and parts of FinOps do not use `require_permission`; they
  only require an active membership. That means any member, including a new Financial or
  Security Officer, could read them. A central deny-by-default route policy now closes this for the four
  profile roles (`core/profile_guard.py`, called from `require_user`).
* Business Owner reachable surface after the change: registry reads, approvals, reports (per owned
  system), incidents, risk findings (per owned system), governance reviews/exceptions/control
  assessments, and the business summary. Everything else, including FinOps, exports, snapshots, SDK
  metadata, evidence, evidence packages and portfolio, is 403 (tested).
* Handlers scoped in this change: governance reviews (list/get/decide), exceptions (list/get),
  control assessments (list), risk findings (list/get), reports (via the shared scope).
  Registry, approvals, incidents and reports were already scoped for AI system owners.

## Decisions applied
1. Business Owner is restricted to assigned systems (accepted behaviour change).
2. Financial and Compliance defaults kept. FinOps exports and trajectories carry costs, tokens and ids only
   (checked in `finops/metering.serialize_span`). Compliance evidence packages are not reachable.
3. Security Officer has no `incident:read` or `risk:read`; only `security:read` and sanitized projections.
4. Scope is operation-level: a mixed-role caller is org-wide for an operation only when a role
   that grants that permission is not owner-scoped.

## Not done / follow-ups
* Legacy roles keep membership-only access on governance and portfolio routes (pre-existing).
* Valid-assurance coverage, requirement-to-evidence linkage, security finding categories, gateway traffic
  share for the security role, personal due-work queues beyond approvals, and RAI/Org Admin chart parity
  are marked Unavailable rather than guessed.
* Destination pages are not individually permission-checked in the UI; the API denies them.
