# Documentation index

**Status:** Canonical
**Last updated:** 2026-12-11

RaiCentral Community Edition is powered by [Ztechnium](https://ztechnium.com). It is one organization that you run yourself.

Start with the [README](../README.md). [Current status](releases/SYSTEM_STATUS.md) overrides older notes when they disagree.

## Run and use the product

1. [README](../README.md) — run locally and use the examples
2. [Deploy with Docker](deployment/docker.md)
3. [Introduction](public/getting-started/introduction.md)
4. [Integration quickstart](public/getting-started/quickstart.md)
5. [Developer lab](../examples/developer_lab/README.md)
6. [REST API](public/integration/rest-api.md)
7. [RAI management MCP server](public/integration/mcp-server.md)
8. [Python SDK](public/integration/python-sdk.md)
9. [TypeScript SDK](public/integration/typescript-sdk.md)

## For developers

1. [Development guide](../DEVELOPMENT.md)
2. [Contributing](../CONTRIBUTING.md)
3. [Test taxonomy](testing/TEST_TAXONOMY.md)
4. [SDK quickstart](developer/SDK_QUICKSTART.md)
5. [Public SDK OpenAPI](api/sdk-v1-openapi.yaml)
6. [API key storage](API_KEY_STORAGE.md)
7. [LLM providers](MULTI_PROVIDER_SETUP.md)
8. [Unified AI gateway (OpenAI-compatible)](developer/UNIFIED_AI_GATEWAY.md)
9. [Cross-provider model management](developer/CROSS_PROVIDER_MODEL_MANAGEMENT.md)
9a. [Routing and fallback](developer/ROUTING_AND_FALLBACK.md)
9b. [Virtual keys and rate limits](developer/VIRTUAL_KEYS_AND_RATE_LIMITS.md)
9b1. [Provider connections and BYOK](developer/PROVIDER_CONNECTIONS_BYOK.md)
9c. [Gateway response caching](developer/GATEWAY_RESPONSE_CACHING.md)
9d. [Streaming and multimodal](developer/STREAMING_AND_MULTIMODAL.md)
9e. [Programmable guardrails](developer/PROGRAMMABLE_GUARDRAILS.md)
9f. [Retrieval and LLM judge on `/v1/execute`](developer/GOVERNED_RETRIEVAL_AND_JUDGE.md)
9f. [MCP gateway](developer/MCP_GATEWAY.md)
9g. [FinOps cost attribution](developer/FINOPS_COST_ATTRIBUTION.md)
9h. [Native framework integrations](developer/FRAMEWORK_INTEGRATIONS.md)
9i. [Trajectory and session observability](developer/TRAJECTORY_OBSERVABILITY.md)
9j. [Prompt capture and version attribution](developer/PROMPT_CAPTURE.md)
10. [Onboarding Step 01 — Community foundations](onboarding/step-01-community-foundations.md)
11. [Onboarding Step 02 — Durable sessions, sources and jobs](onboarding/step-02-sessions-sources-jobs.md)
12. [Onboarding Step 03 — Extraction and AI configuration](onboarding/step-03-extraction-ai-configuration.md)

## For operators

- [Backup, restore, and disaster recovery](operations/BACKUP_RESTORE_DR.md)
- [Authorization performance](operations/AUTHORIZATION_PERFORMANCE.md)
- [Runtime reliability](operations/RUNTIME_RELIABILITY.md)
- [Production operations](operations/PRODUCTION_OPERATIONS.md)
- [Scheduled maintenance](operations/SCHEDULED_MAINTENANCE.md)
- [Bypass prevention](operations/BYPASS_PREVENTION.md)
- [API compatibility](operations/API_COMPATIBILITY.md)
- [Instance / tenant data model](operations/TENANT_OWNERSHIP_MAP.md)
- [Tenant isolation architecture](architecture/TENANT_ISOLATION.md)
- [Instance data model](operations/TENANT_OWNERSHIP_MAP.md)
- [Tamper-evident audit trail](security/TAMPER_EVIDENT_AUDIT.md)
- [Message interception](governance/MESSAGE_INTERCEPTION.md)
- [Tenant isolation verification matrix](security/TENANT_ISOLATION_VERIFICATION.md)
- [Generic audit and SIEM export](security/SIEM_EXPORT.md)
- [Delegation interception](governance/DELEGATION_INTERCEPTION.md)
- [MCP security hardening](security/MCP_SECURITY.md)
- [Safe red-team policy testing](security/POLICY_REDTEAM.md)
- [Agent Control Specification (ACS)](governance/AGENT_CONTROL_SPEC.md)
- [OWASP Agentic Top 10 mapping](security/OWASP_AGENTIC_TOP10_MAPPING.md)
- [Fail-closed behavior](public/operations/fail-closed.md)
- [Security assurance](security/SECURITY_ASSURANCE.md)
- [Threat model](security/THREAT_MODEL.md)
- [Penetration-test regression map](security/PENTEST_REGRESSION.md)
- [Evaluation UI and datasets (RAI-WP30)](developer/EVALUATION_UI.md)
- [Six-dimensional evaluation (RAI-WP31)](developer/EVALUATION_DIMENSIONS.md)
- [Deployment gates and regression (RAI-WP32)](developer/DEPLOYMENT_GATES.md)
- [Explainable risk scoring (RAI-WP33)](developer/EXPLAINABLE_RISK_SCORING.md)
- [Runtime behavior monitoring (RAI-WP34)](developer/RUNTIME_BEHAVIOR_MONITORING.md)
- [Rule-based anomalies and recommendations (RAI-WP35)](developer/RULE_BASED_ANOMALIES.md)
- [Basic incidents (RAI-WP36)](developer/BASIC_INCIDENTS.md)
- [Basic evidence and compliance reports (RAI-WP37)](developer/COMPLIANCE_REPORTS.md)
- [Basic discovery and shadow AI (RAI-WP38)](developer/DISCOVERY_AND_SHADOW_AI.md)
- [Runtime sandbox and peer trust (RAI-WP64)](developer/RUNTIME_SANDBOX_AND_PEER_TRUST.md)
- [Competitive parity validation (RAI-WP65)](governance/COMPETITIVE_PARITY.md)
- [Identity federation Entra/Okta OIDC (RAI-WP53)](developer/IDENTITY_FEDERATION.md)
- [Policy lifecycle and policy-as-code (RAI-WP54)](developer/POLICY_LIFECYCLE.md)
- [Kubernetes Helm deployment (RAI-WP27)](deployment/kubernetes.md)
- [Terraform Helm module (RAI-WP27)](deployment/terraform.md)
- [Kubernetes reference chart](../deploy/helm/rai-control-plane/Chart.yaml)
- [Network enforcement reference deployments (Step 6)](../deploy/network-enforcement/README.md)
- [Endpoint Agent design (proposed)](network-rai/09-endpoint-agent-design.md)

- [Open-core extensions](extensions/OPEN_CORE_EXTENSIONS.md)
- [Commercial licensing and distribution](extensions/COMMERCIAL_LICENSING.md)
