# Changelog

All notable changes to the RaiCentral control plane are documented in this file.
The Python and TypeScript SDKs keep their own changelogs in `packages/`.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Every published release also carries a software bill of materials (CycloneDX and SPDX)
and a vulnerability report as release assets. See the
[Open Source Policy](docs/governance/OPEN_SOURCE_POLICY.md).

## [Unreleased]
- Alembic: merge remaining P0 parallel heads (`r6s7t8u9v0w1`) after WP08/WP09/WP10/WP11/WP12/WP39/WP48 landings.
- Isolated provider credential resolution no longer keeps a request database session on the process-wide proxy, and isolated mode fails closed instead of falling back to settings keys.

### Added (budget approval override and preview)

- A REQUIRE_APPROVAL budget breach opens a real, single-use approval carrying a `budget_override_envelope`; budgets gain `approval_role`, `approval_ttl_seconds`, `max_allowed_overage`. Without an approver role the action is denied (`BUDGET_APPROVAL_ROUTE_MISSING`). Migration `f6b2d4e8a1c7`.
- `POST /v1/risk/budgets/preview`: read-only dry run of the budget controls.
- Behavior change: a generic approval of the same action no longer releases a budget hold.

### Changed (budget enforcement, behavior changes)

- `TOOL_COUNT` budgets now count only tool calls; model calls report `NOT_APPLICABLE` instead of being counted. `TOKEN_USAGE` on a tool call with no token measurement is `NOT_APPLICABLE` (previously `UNAVAILABLE`, which denied under MANDATORY).
- `MONITOR` budgets keep counting past their limit (previously usage stopped at the cap, hiding overrun). Check rows record `ALLOW_FLAGGED`.
- Budget checks are all-or-none: a deny, suspend or approval hold on any applicable budget no longer leaves usage or reservations on sibling budgets.
- Missing actual cost/token measurement at settlement now moves the reservation to `PENDING_RECONCILIATION` and keeps counting it, instead of releasing it.
- Amounts/tokens/cost that are negative, NaN, Infinity, boolean or non-numeric are treated as unavailable and can no longer decrease or poison a counter.
- The silent 500-candidate cap when resolving applicable budgets is removed; more than 2,000 applicable budgets now fails closed (`BUDGET_RESOLUTION_LIMIT`).
- Budgets gain `currency_code` / `currency_state` / `currency_parameter_path`. Existing AMOUNT/COST rules are stamped `LEGACY_UNSPECIFIED` and keep enforcing unchanged; no currency is assumed. A new MANDATORY financial budget requires a currency (`BUDGET_CURRENCY_REQUIRED`). A currency mismatch denies (MANDATORY) or skips (BEST_EFFORT) and is never summed.
- Budget windows: new `window_type` (`FIXED` default, `CALENDAR`, `ROLLING`, `LIFETIME`). Existing rules are stamped `FIXED` and keep their epoch-aligned windows (a legacy 30-day rule is still 30 fixed days, not a calendar month).
  - `CALENDAR`: local day / ISO week (Monday) / month in a declared IANA timezone; periods are `[start, end)` and a DST day is 23 or 25 hours. Requires the new `tzdata` dependency.
  - `ROLLING`: the preceding `window_seconds`, derived from the ledger so usage ages out event by event; late settlements are stamped at the original event time; open holds always count; `next_release_at` replaces a misleading single reset time.
  - `LIFETIME`: one pool that never resets, regardless of edit, disable/re-enable or restart.
  - Changing the period (type/unit/timezone/rolling span) of a rule that already has usage is refused (`BUDGET_WINDOW_CHANGE_BLOCKED`) so usage cannot be laundered; create a new rule instead. Creating CALENDAR/ROLLING/LIFETIME rules can be switched off with `budget_windows_v2_enabled=false`.
  - A downgrade of the window migration is refused while any non-FIXED rule exists.
- Budget thresholds: optional `warning_thresholds` (sorted, unique percentages in (0, 100], e.g. `[50, 80, 100]`; legacy rules derive `[warning_threshold x 100]`). Exactly one persisted event per window instance and threshold (cross-worker unique index), `EXCEEDED` (> 100%) distinct from at-capacity (= 100%), reserved pressure counts, rolling/lifetime thresholds re-arm after a 5-point hysteresis. Delivery state is persisted (`PENDING`/`DELIVERED`/`FAILED`, bounded retries). New endpoints: `GET /v1/risk/budgets/{id}/threshold-events`, `POST /v1/risk/budget-threshold-events/retry`.
- `BudgetCreate.window_seconds` no longer defaults to 3600 in the API model; omitting it still yields the historical 3600s for FIXED rules.
- FinOps budget health: rolling/lifetime pools report derived usage and `projection.status = "unsupported"` instead of an invented run-rate.
- Fixed a duplicate Alembic revision id (`c7d8e9f0a1b2` in two migrations) that produced two heads; the assessment-approval migration is now `c7d8e9f0a1b3`, chained after the virtual-keys migration.

### Security

- Virtual key list/issue/get/revoke/usage now require authenticated human permissions. Request bodies cannot spoof the actor.


### Added

- Virtual API Key management now requires tenant permissions (`virtual_keys:read` / `issue` / `revoke`); the control plane can issue, inspect, and revoke keys on a runtime identity, and provider connections can be registered, granted, validated, and revoked without returning raw upstream secrets.
- RAI-WP53 standard identity federation: Entra/Okta OIDC presets, SAML-via-OIDC
  federation guidance, product `POST /v1/auth/oidc` (fail-closed, no auto-provision),
  optional group→role / department claim mapping, and identity federation tests
  (`identity/federation.py`, `docs/developer/IDENTITY_FEDERATION.md`).
- RAI-WP65 competitive parity validation: machine-readable benchmark of 12 named
  competitors by Core WP category, licensing notes, documented gaps,
  `GET /v1/competitive-parity`, and claim validators (`parity_claim: false`)
  (`governance/competitive_parity.py`, `docs/governance/COMPETITIVE_PARITY.md`).
- RAI-WP64 runtime sandbox and peer verification: sandbox profiles/sessions,
  peer trust receipts, kill-switch fail-closed authorize path, escape/bypass
  checks (path/network/shell/env/process), Risk → Runtime Sandbox console,
  Alembic `a5b6c7d8e9f0` (`runtime_sandbox/`,
  `docs/developer/RUNTIME_SANDBOX_AND_PEER_TRUST.md`).
- RAI-WP38 basic discovery and shadow AI: SDK/manual discovery inventory,
  bypass scan into findings with coverage limits, Risk → Discovery console,
  Alembic `z4a5b6c7d8e9` (`discovery/`, `docs/developer/DISCOVERY_AND_SHADOW_AI.md`).
- RAI-WP37 basic evidence and compliance reports: framework registry with
  illustrative NIST AI RMF / ISO 42001 / EU AI Act mappings, control
  effectiveness report, manual JSON export with digest, and Risk consoles for
  Compliance / Reviews / Exceptions / Evidence Packages
  (`governance/compliance.py`, `docs/developer/COMPLIANCE_REPORTS.md`).
- RAI-WP54 policy lifecycle and policy-as-code: revision snapshots, lint,
  simulation, import/export, publish approvals with exception linkage, and
  additive `policy_revisions` migration (`policy/lifecycle.py`,
  `docs/developer/POLICY_LIFECYCLE.md`).
- RAI-WP36 basic incidents: first-class triage/assign/remediate/resolve APIs,
  append-only audit history endpoint, and Risk → Incidents console
  (`governance/service.py`, `docs/developer/BASIC_INCIDENTS.md`).
- RAI-WP35 rule-based anomalies and recommendations: threshold/frequency
  detectors on WP34 behavior channels, explainable
  `rai.behavior_anomaly.v1` findings, draft-only recommendations that never
  auto-enable policies, anomaly-rules APIs, and Monitoring console panels
  (`risk_intelligence/behavior_anomalies.py`,
  `docs/developer/RULE_BASED_ANOMALIES.md`).
- RAI-WP34 runtime behavior monitoring: INPUT/OUTPUT/ACTION channels over
  evidence events, observations and risk-trend APIs, and Monitoring console
  enhancements (`risk_intelligence/behavior_monitoring.py`,
  `docs/developer/RUNTIME_BEHAVIOR_MONITORING.md`).
- RAI-WP32 deployment gates and regression: version-bound evidence packages,
  gate compare/regression APIs, material-change re-evaluation, dimension
  minimum-score conditions, and Risk → Deployment Gates console
  (`evaluations/evidence.py`, `evaluations/comparison.py`,
  `docs/developer/DEPLOYMENT_GATES.md`).
- RAI-WP33 explainable risk scoring: transparent severity weights, agent/model/
  tool/data attribution on risk states, scoring formula and explanation APIs,
  Risk overview attribution panel (`risk_intelligence/scoring.py`,
  `docs/developer/EXPLAINABLE_RISK_SCORING.md`).
- RAI-WP31 six-dimensional evaluation: task success, response quality, RAG,
  planning/trajectory/tools, security, and cost/latency (TTFT, P95, P99)
  scorecards on evaluation runs (`evaluations/dimensions.py`,
  `GET /v1/evaluation-dimensions`, run detail scorecard UI,
  `docs/developer/EVALUATION_DIMENSIONS.md`).
- RAI-WP30 evaluation UI and datasets: Risk → Evaluations console for suites,
  dataset cases, human-review decisions, live runner catalog, and run results
  (`/risk/evaluations`, human-decision API, `docs/developer/EVALUATION_UI.md`).
- RAI-WP27 Helm and Terraform packaging: expanded `deploy/helm/rai-control-plane`
  (ConfigMap, ServiceAccount, Ingress, secret contract, pre-upgrade Alembic Job),
  Terraform `helm_release` module under `deploy/terraform/rai-control-plane`,
  offline smoke script, and deployment docs (`docs/deployment/kubernetes.md`,
  `docs/deployment/terraform.md`).
- RAI-WP29 prompt capture and version attribution: opt-in body capture,
  agent/prompt catalog version links, retention purge with attribution retained,
  secret redaction (`prompt_capture/`, Alembic `x2y3z4a5b6c7`,
  `docs/developer/PROMPT_CAPTURE.md`).
- RAI-WP28 trajectory and session observability: session↔OTEL trace correlation,
  `trace_id` audit search, OTEL span annotations, secret-scrubbed exports
  (`trajectory_observability/`, `docs/developer/TRAJECTORY_OBSERVABILITY.md`).
- RAI-WP26 native framework integrations: ACS-backed adapters for OpenAI Agents
  SDK, LangGraph, Google ADK, CrewAI, and Microsoft Agent Framework with
  authorize-before-execute bypass guards and contract tests
  (`framework_integrations/`, `docs/developer/FRAMEWORK_INTEGRATIONS.md`,
  `examples/framework_integrations/`).
- RAI-WP25 FinOps and cost attribution: `tenant_id` on metering/settlements,
  tenant + trajectory breakdown dimensions, budget-pressure alerts,
  reconciliation API, and developer docs (`finops/alerts.py`,
  `finops/reconciliation.py`, Alembic `w1x2y3z4a5b6`,
  `docs/developer/FINOPS_COST_ATTRIBUTION.md`).
- RAI-WP24 MCP gateway enhancement: governed discovery and tool calls with
  runtime identity, WP15 security checks, `MCP_PROXY` receipts, and integration
  example (`mcp_gateway/`, `docs/developer/MCP_GATEWAY.md`,
  `examples/mcp_gateway_client/`).
- RAI-WP23 programmable guardrails: INPUT/OUTPUT/TOOL/RAG validators (PII,
  injection, jailbreak, secrets, JSON schema, grounding), local + custom
  providers, WP09 message-policy adapter, `POST /v1/guardrails/evaluate`
  (`guardrails/`, `docs/developer/PROGRAMMABLE_GUARDRAILS.md`).
- RAI-WP22 streaming and multimodal: safe stream lifecycle, cooperative cancel,
  modality allowlist validation, deferred stream usage settlement
  (`provider_gateway/multimodal/`, `docs/developer/STREAMING_AND_MULTIMODAL.md`).
- RAI-WP21 exact and semantic gateway response caching: tenant-safe keys, TTL,
  policy-fingerprint revalidation, no cross-tenant leakage
  (`provider_gateway/caching/`, Alembic `v0w1x2y3z4a5`,
  `docs/developer/GATEWAY_RESPONSE_CACHING.md`).
- RAI-WP19 routing and fallback: route profiles, PRIORITY/ROUND_ROBIN/WEIGHTED
  selection, circuit breakers, policy-checked fallback via `x-rai-route`
  (`provider_gateway/routing/`, Alembic `t8u9v0w1x2y3`,
  `docs/developer/ROUTING_AND_FALLBACK.md`).
- RAI-WP18 cross-provider model management: catalog API, residency columns, allowlist
  evaluation, and provider health probes (`provider_gateway/model_management/`,
  Alembic `s7t8u9v0w1x2`, `docs/developer/CROSS_PROVIDER_MODEL_MANAGEMENT.md`).
- RAI-WP17 unified AI gateway documentation and acceptance suite for the OpenAI-compatible
  governed provider path (receipts + cost attribution): `docs/developer/UNIFIED_AI_GATEWAY.md`,
  `tests/provider_gateway/test_unified_ai_gateway_wp17.py`.
- RAI-WP01 enforcement correctness tests covering ALLOW, DENY, APPROVAL, action-bound
  parameter binding, downstream side-effect checks, and TOCTOU revalidation
  (`tests/runtime_enforcement/test_enforcement_correctness_wp01.py`).
- Disaster recovery helpers under `scripts/disaster_recovery/` (backup, restore, verify),
  expanded RPO/RTO runbook coverage for evidence and keys, `make dr-drill`, and automated
  dump→restore tests (`tests/operations/test_disaster_recovery_wp05.py`) for RAI-WP05.
- Open-core extension foundation (RAI-WP08): versioned extension manifests, backend entitlements table, admin discovery API, and `require_extension` dependency that never gates core governance.
- Authorization performance harness and runbook (P50/P95/P99 + throughput) under
  `scripts/perf/authorization_bench.py`, `docs/operations/AUTHORIZATION_PERFORMANCE.md`,
  and `tests/runtime_enforcement/test_authorization_performance_wp02.py` (RAI-WP02).
- Runtime reliability hardening: conflicting execution-report rejection, stale STARTED aging, idempotency race recovery, and `docs/operations/RUNTIME_RELIABILITY.md` (RAI-WP03).
- Production operations: HA Helm overlay (`values-ha.yaml`), outage-drill script/docs, and
  `/ready` returns HTTP 503 when dependencies are unavailable (RAI-WP06).
- Bypass prevention proofs: static NetworkPolicy/nftables/fail-closed validators and
  `docs/operations/BYPASS_PREVENTION.md` (RAI-WP04).
- Security hardening docs: threat model, pen-test regression map, and WP07
  negative regression anchors (`tests/security/`) (RAI-WP07).
- RAI-WP39: Core SaaS tenant isolation architecture (`tenants` table, membership/outbox
  `tenant_id`, API/job/cache/storage helpers, single→default-tenant migration). Community
  Edition remains `TENANCY_MODE=single` by default; multi mode denies spoofed `X-Tenant-ID`.
- RAI-WP12: generic audit / SIEM export — versioned `raicentral.audit.v1` envelopes,
  HMAC-signed export, durable `siem_export_outbox` with retries, deduplication, and
  secret redaction (vendor connectors remain RAI-WP42).
- RAI-WP11: tamper-evident audit trail — hash-chained `audit_trail_entries`, HMAC-signed
  checkpoints, independent verifier, and deletion/gap detection against trusted anchors.
- Safe red-team policy testing (RAI-WP13): reusable inert suites, expected vs actual
  decisions, mocked side-effect checks, and attack success rate metrics
  (`docs/security/POLICY_REDTEAM.md`).
- Delegation interception (RAI-WP10): agent-to-agent handoff gate with sender/receiver
  identity checks, scope intersection, revocation, depth/cycle denial, and receipts
  (`docs/governance/DELEGATION_INTERCEPTION.md`).
- MCP security hardening (RAI-WP15): tool poisoning, schema drift, typosquatting,
  and argument/result schema validation with inert regression fixtures
  (`docs/security/MCP_SECURITY.md`).
- Message interception (RAI-WP09): mandatory INPUT/OUTPUT policy decisions with
  destination/content binding, approval, receipts, and streaming safety
  (`docs/governance/MESSAGE_INTERCEPTION.md`).
- RAI-WP48: commercial licensing infrastructure — signed `license.document.v1` entitlements, public/private distribution descriptors, safe premium expiry/downgrade; Core governance paths remain license-ungated.
- OpenSSF Best Practices (passing) and CodeQL badges in the README.
- `MAINTAINERS.md`: the project's maintainers and their roles. The Open Source Policy names
  the OSS Program Manager and Security Assurance Lead, and SECURITY.md names who handles
  reports.

## [1.0.2] - 2026-12-01

Security release. No database schema changes. Check these before upgrading from 1.0.1:

- **Evidence encryption key:** production now refuses to start with an
  `EVIDENCE_ENCRYPTION_KEY` shorter than 32 characters. If yours is shorter, set the old key as
  `EVIDENCE_ENCRYPTION_KEY_PREVIOUS` and a new 32+ character key as `EVIDENCE_ENCRYPTION_KEY`
  (see docs/deployment/docker.md, "Rotate the encryption key").
- **Cookie sessions:** clients that authenticate with the session cookie alone
  (`AUTH_SET_COOKIES=true`, no `Authorization` header) must send `X-CSRF-Token` on
  state-changing requests. The console is unaffected.
- **CORS:** the default allowed origin is `http://localhost:3000` instead of `*`. Deployments
  that relied on the default must set `CORS_ALLOWED_ORIGINS` (production already required it).

### Security

- The backend image runs Python 3.13 (`python:3.13-slim`) instead of 3.12, which includes
  the fix for CVE-2025-13836 in the interpreter. It also no longer ships the base image's
  `pip`, whose bundled `msgpack`, `urllib3` and `setuptools` were reported by image scans.
  The app runs from the uv-managed `/app/.venv` and never used it.
- Upgraded mako to 1.4.3 (CVE-2026-102991).
- `cross-spawn` 7.0.6 -> 7.1.2 in UI lint tooling (GHSA-ghv9-86vm-4v8m, critical; dev only,
  through ESLint).
- OIDC verification refuses identity-provider keys weaker than RSA 2048 bits or EC P-256.
  PyJWT alone accepted them.
- Production startup refuses an evidence encryption key shorter than 32 characters (was a
  warning). **Upgrade note:** if your key is shorter, set the old key as
  `EVIDENCE_ENCRYPTION_KEY_PREVIOUS` and a new 32+ character key as `EVIDENCE_ENCRYPTION_KEY`,
  so stored webhook secrets stay readable (docs/deployment/docker.md, "Rotate the encryption
  key"). CSRF tokens carry a 128-bit HMAC tag instead of 64 bits.
- Cookie-authenticated requests that change state must carry the CSRF token
  (`X-CSRF-Token` matching the `rai_csrf` cookie). The check was defined but never applied, so
  these requests were protected only by `SameSite=Lax`. An `Authorization` header now takes
  precedence over the session cookie and, when present, is the only credential considered;
  the refresh endpoint prefers a refresh token in the request body over the cookie. The
  console, which sends both, is unaffected.
- The default CORS origin is the local console (`http://localhost:3000`) instead of `*`.
- Content-evaluator endpoints must be `http` or `https`.
- Assistant API errors return fixed messages (CodeQL `py/stack-trace-exposure`); invalid
  actions are logged as an event without the caller-supplied text.
- The example Nginx configuration allows only TLS 1.2/1.3 with (EC)DHE key exchange, so every
  connection has forward secrecy, and sets HSTS.

### Fixed

- Semgrep was not scanning: the pinned `semgrep-action` crashed on the current rules without
  failing CI. CI now runs a pinned Semgrep CLI that fails on any finding (on pull requests, on
  findings the pull request introduces); the 20 findings it reported were fixed or triaged (see
  `docs/security/SECURITY_ASSURANCE.md`).
- Running Alembic migrations in-process no longer disables the application's existing loggers.

### Added

- `docs/security/SECURITY_ASSURANCE.md`: secure design principles, vulnerability classes and
  mitigations, cryptography and TLS, and the vulnerability and static-analysis records.

### Changed

- CI tests the backend on Python 3.12 (the minimum supported) and 3.13 (what the image
  runs), and reports branch coverage. CodeQL also runs daily.
- Dependabot waits 7 days before proposing a new version (security updates are not delayed).

## [1.0.1] - 2026-11-30

Security and maintenance release. No API or database changes; upgrading from 1.0.0 needs
no migration.

### Added

- README states the problem RaiCentral solves and links the website, docs, API references,
  issues and contribution guide. CONTRIBUTING describes the pull request process and the
  coding standards. Bug report and feature request issue forms, and a pull request template.

### Changed

- The control plane UI image now runs the standalone Next.js server on plain `node`. It no
  longer ships the full `node_modules`, pnpm, npm, corepack or yarn, and applies Alpine
  security updates at build time. The image is about 360 MB instead of 1.56 GB.
- One version for the control plane: `pyproject.toml`. The API, CLI, MCP server and health
  endpoints read it instead of hardcoding their own.
- CI builds and scans the UI image with Trivy on every pull request, as it does the backend.

### Fixed

- Backend and frontend test suites pass in CI: test isolation on the shared database,
  stale mocks, and tests that depended on live DNS or timing.

### Security

- Replaced the unmaintained `python-jose` with PyJWT for session tokens, OIDC verification
  and Google service-account assertions. This removes `python-jose`, `ecdsa`, `rsa`,
  `pyasn1` and `six`, clears the critical `python-jose` and high `ecdsa` findings, and
  CI's dependency audit no longer ignores any advisory.
- Upgraded Vitest to 4.1.12 and pinned `postcss-selector-parser` to 6.1.5 or later, for
  four moderate advisories in UI build and test tooling. `pnpm audit` reports none.
- Removed 2 critical and 66 high-severity findings (Trivy) from the UI image, all in build
  tooling that the image no longer ships.
- Upgraded Next.js to 15.5.29.
- Idempotency keys and chat conversation IDs use `crypto.getRandomValues` instead of
  `Math.random()` where `crypto.randomUUID` is unavailable.
- Scorecard action updated to v2.6.0, whose image is still published.

## [1.0.0] - 2026-11-30

First tagged release of the RaiCentral Community Edition control plane, under the
Apache License 2.0.

### Added

- First-run setup API, AI system extraction, and policy creation for new installs
- AI onboarding Steps 05–08: governance and control proposals, final review and controlled
  application, runtime connection and control verification, incremental updates and change impact
- RAI assistant with chat and execution, including FinOps and reporting endpoints in its catalog
- Management MCP server with OAuth and governance tools
- Alert integrations, configurable governance webhooks, WhatsApp alerts through the Meta Cloud API,
  and last-event tracking on alert channels
- Elasticsearch integration for log sync and search
- Light and dark dashboard themes and the RaiCentral brand theme
- Path-prefixed API deployments behind a reverse proxy
- CodeQL and OpenSSF Scorecard workflows, Dependabot configuration, and a release SBOM workflow
- Open Source Policy covering license compliance and security assurance
- `LICENSING.md` explaining the Apache-2.0 Community Edition and paid enterprise services

### Changed

- Hardened Docker Compose and environment defaults for Community Edition deployments
- Approval workflow can resend an action without an approval ID

### Fixed

- `platform_support` stays read-only on governance writes
- CLI provisions administrators with the canonical RBAC model
- Tool requests reject invalid policy effects
- MCP sign-in behind a path prefix
- Alert integrations migration revision ID collision

### Security

- Upgraded msgpack to 1.2.4, opentelemetry to 1.45.2, and pyasn1 to 0.6.5 to fix
  known vulnerabilities
- Pinned GitHub Actions to commit SHAs, and verified checksums for gitleaks and Grype
- Documented a secure Community Edition deployment path (`.env.production.example`,
  `docker-compose.prod.yml`)

[Unreleased]: https://github.com/ztechnium/raicentral/compare/v1.0.2...HEAD
[1.0.2]: https://github.com/ztechnium/raicentral/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/ztechnium/raicentral/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/ztechnium/raicentral/releases/tag/v1.0.0
