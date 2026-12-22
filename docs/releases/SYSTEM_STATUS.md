# RaiCentral Community Edition — current status

**Status:** Canonical

**Last reviewed:** 2026-12-13

**Product stage:** Alpha

**Powered by:** [Ztechnium](https://ztechnium.com)

This page records what this single-organization edition implements. It is not a production-readiness or certification statement.

## Summary

The control plane can register AI systems and agents, issue runtime identity, evaluate policy, require human approval, authorize or deny actions before they run, and store trajectory and oversight records. A Next.js UI, PostgreSQL migrations, Docker Compose, and Python and TypeScript SDKs ship with the service.

A new install starts with default roles, one governance profile, the default tenant (`slug=default`), and the bootstrap admin in `.env.example`. Sample MCP templates are optional (`make seed-mcp-catalog`). Community Edition defaults to single-tenant mode; multi-tenant isolation is available as Core architecture (`TENANCY_MODE=multi`) without claiming a hosted SaaS offering.

No certification has been granted. Words such as certified, compliant, or production-ready are not claims of this edition.

## Implemented areas

| Area | What this edition ships |
|---|---|
| Engineering baseline | Alembic migrations, GitHub Actions CI, Ruff, mypy on core modules, pytest, Vitest, Playwright smoke |
| Registry | AI systems, agents, immutable versions, dependencies, resource catalog |
| Identity | Runtime identities and credentials |
| Policy | Policy library and RAI rules |
| Approval | Action-bound human approval before a held action runs. Automatic holds attach the configured approver role; wrong roles cannot vote; digest-only matching is allowed only when unique |
| Runtime enforcement | Authorize or deny a tool, MCP, or model action before it runs, with decision receipts |
| Unified AI gateway | OpenAI-compatible `/providers/openai/v1` (and other provider mounts): govern-then-forward, receipts, cost attribution metadata (RAI-WP17) |
| Cross-provider models | Provider/model catalog, credential allowlists, residency fields, health probes (RAI-WP18) |
| Gateway routing | Route profiles, load balancing, circuit breakers, policy-checked fallback (RAI-WP19) |
| Virtual keys | Scoped gateway keys, RPM/TPM limits, revocation, concurrent usage reservations (RAI-WP20); console issue/revoke on runtime identities with `virtual_keys:*` permissions |
| Provider connections | ENVIRONMENT secret references, runtime grants, fail-closed isolated routing when `PROVIDER_GATEWAY_ISOLATED_CREDENTIALS=true` |
| Gateway response cache | Exact + semantic caching with tenant-safe keys, TTL, and policy revalidation (RAI-WP21) |
| Streaming / multimodal | Safe streaming lifecycle, cooperative cancel, modality allowlist, stream usage settlement (RAI-WP22) |
| Agent Control Spec | ACS v1.0.0 versioned adapter for MESSAGE / HANDOFF / TOOL_HOOK with authoritative decision preservation and conformance suite (RAI-WP16) |
| Native framework integrations | OpenAI Agents SDK, LangGraph, Google ADK, CrewAI, Microsoft Agent Framework adapters over ACS with no-bypass contract tests (RAI-WP26) |
| Trajectory / session observability | Session↔OTEL trace correlation, audit/trace search, secret-scrubbed exports (RAI-WP28) |
| Prompt capture / version attribution | Opt-in prompt body capture, agent/catalog version links, retention purge, redaction (RAI-WP29) |
| Helm / Terraform packaging | Reproducible CE Helm chart with secret refs, pre-upgrade Alembic Job, HA overlay, Terraform `helm_release` module, offline smoke (RAI-WP27) |
| Evaluation suites / runs UI | Console for suites, dataset cases, human review decisions, live runner catalog, and run results (RAI-WP30) |
| Six-dimensional evaluation | Task success, response quality, RAG, planning/trajectory/tools, security, cost/latency (TTFT/P95/P99) scorecards on runs (RAI-WP31) |
| Deployment gates | Version-bound evidence, gate decisions, waivers, version comparison/regression, and re-evaluation on material changes (RAI-WP32) |
| Explainable risk scoring | Transparent severity weights with agent/model/tool/data attribution and score explanations (RAI-WP33) |
| Runtime behavior monitoring | INPUT/OUTPUT/ACTION observation channels, findings linkage, and risk trends (RAI-WP34) |
| Rule-based anomalies | Threshold/frequency detectors on behavior channels with explainable draft recommendations; no auto policy changes (RAI-WP35) |
| Basic incidents | Open, triage, assign, remediate, resolve with append-only audit history (RAI-WP36) |
| Policy lifecycle | Policy-as-code revisions with lint, simulation, import/export, and publish approvals (RAI-WP54) |
| Compliance reports | Framework registry, NIST/ISO/EU mappings, control effectiveness, review/exception consoles, manual export (RAI-WP37) |
| Discovery / shadow AI | SDK/manual inventory, bypass discovery findings with coverage limits (RAI-WP38) |
| Runtime sandbox / peer trust | Sandbox profiles/sessions, peer verification receipts, kill-switch fail-closed, escape checks (RAI-WP64) |
| Competitive parity benchmark | 12 named competitors by category with licensing and gaps; parity_claim always false (RAI-WP65) |
| Identity federation | OIDC (Entra/Okta presets); SAML via IdP OIDC federation; roles/departments/custom permissions; claim maps (RAI-WP53) |
| OWASP Agentic Top 10 mapping | Evidence-backed ASI01–ASI10 FULL/PARTIAL/MISSING matrix; no certification claim (RAI-WP14) |
| Evidence | Trajectories and the runtime audit explorer. A client `conversation_id` can still be stored on a trajectory. There is no Conversations page |
| Risk | Overview, budgets, findings, monitoring, emergency controls, and content evaluation |
| FinOps | Model/agent/system/trajectory/tenant cost attribution, pricing states, budgets, alerts, reconciliation (RAI-WP25) |
| Reporting | Operational reports and one portfolio overview |
| Team | One company profile (default tenant), departments, membership roles, and platform users and roles on Team & roles |
| Tenant isolation | Core `tenants` table, membership/outbox `tenant_id`, API/job/cache/storage helpers; CE defaults to single tenant (RAI-WP39); defensive verification matrix for IDOR/SQL/jobs/events/cache/export/credentials/restore (RAI-WP49) |
| Commercial licensing | Signed/versioned premium entitlements + private distribution descriptors; Core governance remains ungated (RAI-WP48) |
| Product surface | Sign-in at `/`, `/sdk/v1`, webhooks, API keys, Python SDK, TypeScript SDK |
| LLM prompt module | `POST /v1/execute`. Observed prompts open in Trajectories. Client API Keys remain supported and are deprecated pending migration |

The console sidebar is Dashboard, Reports, Onboarding, AI Systems, Resource Catalog, Policy Library, RAI Rules, Runtime Identities, Trajectories, Approvals, Audit Explorer, Risk (including Evaluations and Deployment Gates), FinOps, Portfolio overview, Team & roles, API Keys, Settings, and Webhooks.

These areas have application code. Operational evidence — backups, an identity provider, and uptime — is still required before any production claim. See [backup and restore](../operations/BACKUP_RESTORE_DR.md).

## Not in this edition

- A public marketing site, company registration, or a console tenant/organization switcher
- The legacy `organizations` table / `organization_id` / `X-Organization-ID` header (replaced by Core `tenants` + optional `X-Tenant-ID` in multi mode)
- Hosted multi-tenant SaaS operations (provisioning, billing) — architecture only until WP50+
- Conversations list and detail pages
- Console pages that remain deferred: test console, interventions, controls catalog page, due work, and some portfolio drill-down pages
- Audit logs, feature flags, and the pilot dashboard (compliance reports, reviews, exceptions, and evidence packages are available under Risk — RAI-WP37)

Some of those still have backend modules. They are not part of the community console.

## Explicitly out of scope for this status page

- Regulatory certification or a completed assurance evidence pack
- A claim that Microsoft Agent Governance Toolkit is bundled or required at runtime
- Live availability of any hosted environment

## How to verify

```bash
docker compose up --build
curl -fsS http://localhost:8001/health
curl -fsS http://localhost:8001/ready
```

Backend tests need PostgreSQL. See [DEVELOPMENT.md](../../DEVELOPMENT.md).
