# Threat model (RAI-WP07)

Scope: **RaiCentral Community Edition** self-hosted control plane (API, worker,
console, SDKs, network-enforcement references). This is **not** a certification
or compliance attestation.

Last reviewed with RAI-WP07. Complements [SECURITY_ASSURANCE.md](SECURITY_ASSURANCE.md)
and [SECURITY.md](../../SECURITY.md).

## 1. Assets

| Asset | Why it matters |
|-------|----------------|
| Runtime identity + credentials | Impersonation → unauthorized tool/model actions |
| Policy decisions / approvals | Bypass → ungoverned side effects |
| Evidence / receipts / audit trail | Tampering hides abuse |
| Provider API keys (gateway-only) | Direct provider spend / data exfil |
| Webhook secrets / encryption keys | Forged events or decryptable secrets |
| Admin / platform sessions | Privilege escalation in the console |

## 2. Actors

| Actor | Intent |
|-------|--------|
| Honest agent with stolen/over-scoped credential | Abuse granted powers |
| Malicious insider with console access | Weaken policy / export evidence |
| External attacker on network / SSRF path | Reach metadata, private nets, or forge callbacks |
| Compromised workload trying direct provider egress | Bypass gateway governance |
| Supply-chain / dependency attacker | Vulnerable library or poisoned image |

## 3. Trust boundaries

1. **Workload → RaiCentral gateway** — only runtime credentials; no provider keys.
2. **Gateway → providers / MCP / tools** — allowlisted upstreams; SSRF guards.
3. **Browser → console API** — cookie CSRF + roles; Bearer bypasses cookie CSRF by design.
4. **Integrations → webhooks** — signed payloads; destination URL validation.
5. **Infrastructure** — NetworkPolicy / nftables deny direct catalog egress in ENFORCE (RAI-WP04).

## 4. STRIDE summary

| Threat | Example | Mitigations | Regression |
|--------|---------|-------------|------------|
| Spoofing (S) | Stolen API key / forged OIDC `alg=none` | Hashed keys; JWKS alg allowlist; mTLS proxy proof | `tests/sdk/test_audit_p0_security.py`, trust boundaries |
| Tampering (T) | Altered approval / receipt | Server-side consume; fail-closed on conflict (WP03) | approval + runtime reliability tests |
| Repudiation (R) | Deny a governed action happened | Receipts + evidence + audit logs (redacted) | evidence / audit tests |
| Information disclosure (I) | Secrets in logs / error bodies | Redaction; fixed client errors; Fernet at rest | `test_log_redaction.py`, security_config |
| Denial of service (D) | Exhaust rate limits / hang deps | Rate limits; readiness 503; drain | WP06 ops tests |
| Elevation of privilege (E) | Cookie CSRF; broaden `system_id` | Double-submit CSRF; authority binding | `test_cookie_csrf.py`, trust boundaries |
| Bypass | Direct `api.openai.com` | Network ENFORCE + bypass detection | WP04 bypass prevention tests |
| SSRF | `169.254.169.254` | Upstream guard metadata/private blocks | `test_upstream_security.py` |

## 5. Residual risks (accepted / operator-owned)

- TLS termination is at the reverse proxy — operators must deploy the Mozilla intermediate profile (`deploy/nginx/raicentral.conf.example`).
- Live cluster egress drills remain operator-run (`deploy/network-enforcement/ACCEPTANCE_TESTS.md`).
- External pen-tests should use [PENTEST_REGRESSION.md](PENTEST_REGRESSION.md) as the minimum retest set after findings.

## 6. Remediation workflow

1. Report via [SECURITY.md](../../SECURITY.md).
2. Record finding severity (CVSS) and affected surface.
3. Fix in a focused PR with a **negative regression test**.
4. Link the test from PENTEST_REGRESSION.md.
5. Update SECURITY_ASSURANCE remediation table on release.
