# Security assurance

This document is the evidence behind RaiCentral's answers to the
[OpenSSF Best Practices](https://www.bestpractices.dev/en/projects/17338) security criteria. It complements
[SECURITY.md](../../SECURITY.md) (how to report a vulnerability) and the
[Open Source Policy](../governance/OPEN_SOURCE_POLICY.md) (how vulnerabilities are handled).

It is reviewed at every release. Last reviewed: 2026-12-01, for v1.0.2.

## 1. Secure design principles

How RaiCentral applies the [Saltzer and Schroeder principles](https://web.mit.edu/Saltzer/www/publications/protection/)
named in the OpenSSF criteria:

| Principle | How RaiCentral applies it | Where |
|---|---|---|
| Fail-safe defaults | Governance decisions fail closed: if identity, policy or an approval cannot be verified, the action is denied. Production startup refuses default or short secrets and wildcard CORS with credentials. The default CORS origin is the local console, not `*`. | `core/security_config.py`, `core/config.py`, CONTRIBUTING "What to change" |
| Complete mediation | Every governed action is authorized on the server for each request; callers cannot choose their own risk tier, approval state or effective permissions. Approvals are single-use and bound to one action. | `runtime_enforcement/`, `approval/` |
| Least privilege | Each agent runs with its own runtime identity and scoped credentials; platform roles only authorize the admin console; the containers run as non-root users; the UI image ships only the standalone server. | `identity/`, `Dockerfile`, `control-plane-ui/Dockerfile` |
| Economy of mechanism | One authorization path (policy engine) and one credential model per identity type; standard libraries for all cryptography. | `policy/`, section 3 |
| Open design | All security mechanisms are in this public repository under Apache-2.0; nothing relies on secrecy of the code. | this repository |
| Separation of privilege | Consequential actions can require a named human approver in addition to the agent's own authorization; step-up authentication (ACR/AMR) can be required for approvers. | `approval/` |
| Least common mechanism | Tenancy is one organization per instance; runtime identities, credentials and evidence are separated per agent and AI system. | `README.md`, `identity/` |
| Psychological acceptability | Safe defaults work out of the box (`docker compose up`), and production hardening is a documented override with startup checks rather than optional reading. | `docs/deployment/docker.md` |
| Input validation with allowlists | Request bodies are validated with Pydantic models; outbound destinations use host allowlists; evaluator endpoints must be `http`/`https`; uploads are checked by content type and size. | `provider_gateway/production/upstream_guard.py`, `evaluations/runners.py`, `onboarding/` |

## 2. Common vulnerability classes and mitigations

| Class (OWASP / CWE) | Mitigation in RaiCentral |
|---|---|
| Broken access control (CWE-284, CWE-639) | Server-side authorization on every route (`require_tenant`, role and permission checks); IDs from another session or tenant are rejected; tests in `tests/authorization/` and `tests/onboarding/test_intake_permissions.py`. |
| Injection: SQL (CWE-89) | SQLAlchemy ORM and bound parameters; the only formatted SQL is in two migrations and uses module constants (annotated for Semgrep). |
| Injection: OS command (CWE-78) | No shell invocation in the server; document parsers run as a child process with a fixed argument list and limits. |
| Cross-site scripting (CWE-79) | React escapes output by default; no `dangerouslySetInnerHTML` with user data. |
| Cross-site request forgery (CWE-352) | A session cookie is used as a credential only when the request has no `Authorization` header; a state-changing request authenticated that way (including a refresh by cookie) must carry the double-submit CSRF token: `X-CSRF-Token` matching the `rai_csrf` cookie, HMAC-SHA256 with a 128-bit tag (`core/csrf.enforce_cookie_csrf`). An `Authorization` header, when present, is the only credential considered, so it cannot be used to skip the check. Cookies are `SameSite=Lax`, and CORS origins are explicit. Tests: `tests/api/test_cookie_csrf.py`. |
| Server-side request forgery (CWE-918) | Upstream URL allowlists, private-address and cloud-metadata blocking, DNS pinning with rebinding checks; `http`/`https` only for evaluator endpoints. |
| Authentication failures (CWE-287) | Argon2id passwords; signed sessions; OIDC tokens verified against the issuer's JWKS with an algorithm allowlist (no `none`, no HMAC) and minimum key sizes. |
| Sensitive data exposure (CWE-200, CWE-209) | API errors return fixed messages; details go to the server log. Secrets are encrypted at rest (Fernet) or stored as SHA-256 of high-entropy tokens; logs are redacted (`tests/architecture/test_log_redaction.py`). |
| Insecure deserialization (CWE-502) | JSON only; no pickle or YAML loading of untrusted input; Office files parsed with `defusedxml`. |
| Vulnerable components (CWE-1104) | pip-audit, pnpm audit, Trivy and Grype in CI and on every release; Dependabot weekly with a 7-day cooldown; SBOMs on every release. |
| Secrets in code (CWE-798) | gitleaks scans the full history on every pull request. |
| Weak randomness (CWE-330) | Python `secrets` and browser `crypto.getRandomValues` for all tokens and IDs. |

## 3. Cryptography

### Algorithms, key lengths and how weaker settings are refused

| Use | Algorithm | Default and minimum strength | Weaker settings |
|---|---|---|---|
| Session and admin tokens | HMAC-SHA256 (JWT HS256) | Secret of 32 or more characters | Production startup refuses a secret shorter than 32 characters or a known default (`core/security_config.py`). |
| OIDC ID tokens and runtime OIDC tokens (externally supplied keys) | RS256/384/512, PS256/384/512, ES256/384/512 | RSA 2048 bits or more; EC P-256, P-384 or P-521 | `none` and HMAC algorithms are refused; RSA keys under 2048 bits and other curves are refused (`sdk/jwks.py`, `verification_key`). |
| Google service-account assertion | RS256 | Key issued by Google (2048-bit RSA) | Keys are generated by Google, not configurable. |
| Encryption of stored webhook secrets | Fernet (AES-128-CBC with HMAC-SHA256) | Key derived with SHA-256 from `RAI_EVIDENCE_ENCRYPTION_KEY`, 32 or more characters | Production startup refuses a default or shorter key. To rotate, set the old key as `EVIDENCE_ENCRYPTION_KEY_PREVIOUS` so stored secrets stay readable (see the deployment guide). |
| Webhook signatures | HMAC-SHA256 | 256-bit random secret (`whsec_` + 32 random bytes) | Secrets are generated, not chosen. |
| CSRF tokens | HMAC-SHA256, 128-bit tag | 256-bit random value | Not configurable. |
| Passwords | Argon2id (argon2-cffi defaults, RFC 9106) | | Not configurable. |
| Runtime credentials and API keys | 256-bit random secrets, stored as SHA-256 | | Not configurable. |
| TLS | Terminated by the reverse proxy | TLS 1.2 and 1.3, (EC)DHE only | See section 4. |

All cryptography comes from maintained open source libraries (PyJWT, cryptography, argon2-cffi);
RaiCentral implements no cryptographic primitive itself.

### Known weaknesses

No algorithm with a known serious weakness is used: no MD5, SHA-1, DES, 3DES or RC4 for security, and
no RSA key exchange. SHA-256 is used for fingerprints and for hashing high-entropy tokens, never for
passwords.

## 4. TLS and forward secrecy

RaiCentral's containers speak plain HTTP on the loopback interface; TLS is terminated by a reverse proxy.
The supported configuration, [`deploy/nginx/raicentral.conf.example`](../../deploy/nginx/raicentral.conf.example),
follows the Mozilla "intermediate" profile: TLS 1.2 and 1.3 only, and only ECDHE or DHE key exchange, so
every connection has forward secrecy. Session tickets are off, and HSTS is set.

Verified on 2026-12-01 with Nginx 1.30.8 and `openssl s_client`: a client offering only
`AES128-GCM-SHA256` (RSA key exchange) and a TLS 1.1 client are both refused;
`ECDHE-ECDSA-AES128-GCM-SHA256` on TLS 1.2 and TLS 1.3 are accepted.

Outbound connections (identity providers, model providers, webhooks) use `httpx` with certificate
verification on, and the platform's default TLS settings.

## 5. Vulnerability remediation record

v1.0.0 (2026-11-30) was the first release. Vulnerabilities found in it by the release scans were fixed
in v1.0.1 the same day. Publication dates are from the Trivy database.

### Critical and high, shipped in v1.0.0 and fixed in v1.0.1

| Vulnerability | Component | Severity | Published | Fixed in | How |
|---|---|---|---|---|---|
| CVE-2026-85394 | python-jose 3.5.0 | Critical | 2026-09-03 | v1.0.1 | Replaced python-jose with PyJWT (#35) |
| CVE-2024-23342 | ecdsa 0.19.2 | High | 2024-01-23 | v1.0.1 | Removed with python-jose (#35) |
| CVE-2025-68121 and 25 more | Go standard library in a build tool | Critical, High | 2025-12-02 to 2026-10-21 | v1.0.1 | UI image no longer ships build tooling (#33) |
| CVE-2026-59873 and 8 more | npm `tar` | Critical, High | 2026-01-16 to 2026-08-13 | v1.0.1 | (#33) |
| CVE-2025-69262 and 10 more | pnpm 9.15.0 | High | 2026-01-07 to 2026-08-31 | v1.0.1 | (#33) |
| 14 more (glob, minimatch, brace-expansion, cross-spawn, picomatch, ip-address, pacote, sigstore) | npm tooling | High | 2024-11-08 to 2026-09-28 | v1.0.1 | (#33) |

The full list per release is in the Grype reports attached to each
[release](https://github.com/ztechnium/raicentral/releases).

### Medium or higher with a fix available, still in v1.0.1 and fixed in v1.0.2

| Vulnerability | Component | Severity | Published | Fixed in | How |
|---|---|---|---|---|---|
| CVE-2025-13836 | CPython 3.12.16 (backend image) | High | 2025 | v1.0.2 | Backend image on Python 3.13 (#37) |
| CVE-2026-102991 | mako 1.4.1 (via Alembic) | Medium | 2026-09-30 | v1.0.2 | Upgraded to mako 1.4.3 |
| CVE-2025-8869, CVE-2026-3219, CVE-2026-6357, CVE-2026-8643, CVE-2026-13346 | pip 25.0.1 in the base image (unused at runtime) | Medium | 2025-09-24 to 2026-07-29 | v1.0.2 | pip removed from the backend image (#37) |

### Without an upstream fix

The backend image is based on Debian `python:3.13-slim`. At the time of review, its OS packages (glibc,
util-linux, curl, openssl, tar, gcc) have high and medium advisories for which Debian has not released
a fix, or has marked "won't fix". They are tracked by the release scans and picked up through the
weekly Dependabot Docker update as soon as Debian ships a fix. The UI image (Alpine) has one medium
BusyBox advisory (CVE-2025-60876) without an Alpine fix, handled the same way.

## 6. Static analysis findings and their triage

Tools: CodeQL (`security-and-quality`; Python, JavaScript/TypeScript, Actions) on every pull request,
every push to `main` and daily; Semgrep (`p/default`) on every pull request and push, failing on any
finding (on pull requests, on any finding the pull request introduces); Ruff and ESLint.

| Date | Tool | Finding | Severity | Outcome |
|---|---|---|---|---|
| 2026-11-30 | CodeQL | `js/insecure-randomness`: `Math.random()` in IDs reaching a security context | High | Fixed in #31 (crypto-based IDs) |
| 2026-11-30 | CodeQL | `py/stack-trace-exposure` in `assistant/api.py` (2 places) | Medium | Fixed in v1.0.2: fixed messages; details logged |
| 2026-12-01 | Semgrep | Semgrep had not been running: the pinned action crashed on the current rules without failing CI | Process | Fixed: pinned Semgrep CLI that fails on findings |
| 2026-12-01 | Code review | CSRF protection was defined but never applied, so cookie-authenticated mutations were protected only by `SameSite=Lax` | Medium | Fixed in v1.0.2: the check runs where the cookie is chosen as the credential |
| 2026-12-01 | Semgrep | `wildcard-cors`: default CORS origin `*` | Warning | Fixed: default is the local console; production already refused `*` with credentials |
| 2026-12-01 | Semgrep | `dynamic-urllib-use-detected` (evaluator endpoint) | Warning | Fixed: `http`/`https` only. 4 other cases annotated: scheme already validated or fixed `https` host |
| 2026-12-01 | Semgrep | `dependabot-missing-cooldown` (4) | Medium | Fixed: 7-day cooldown |
| 2026-12-01 | Semgrep | `uv-missing-dependency-cooldown` | Medium | Accepted: a resolver cooldown would block urgent security upgrades; Dependabot's cooldown covers routine updates |
| 2026-12-01 | Semgrep | `unverified-jwt-decode` (3) | Error | False positive: reads the token type or issuer only; the token is fully verified before use. Annotated |
| 2026-12-01 | Semgrep | SQL text in two migrations (3 rules) | Error, Warning | False positive: built from module constants. Annotated |
| 2026-12-01 | Semgrep | `python-logger-credential-disclosure` | Warning | False positive: `GcpTokenError` messages are fixed text. Annotated |
| 2026-12-01 | Semgrep | `non-literal-import` | Warning | False positive: names come from the package itself. Annotated |
| 2026-12-01 | Semgrep | `spawn-shell-true` in `examples/` | Error | Accepted for an example script: Windows needs a shell to run `npx.cmd`; the command comes from the user's own config. Annotated |

Each annotation is an inline `nosemgrep` comment with the reason, so it is reviewed with the code.

## 7. Dynamic analysis

RaiCentral does not yet run qualifying dynamic analysis (fuzzing or a dynamic application security
scanner). The test suites run against a real PostgreSQL database and the running API, with 71% branch and
statement coverage combined. There are therefore no dynamic-analysis findings to fix.
Adding an API fuzzer or an OWASP ZAP baseline scan before major releases is planned.

## 8. Primary developer confirmation

For the OpenSSF criteria `know_secure_design` and `know_common_errors`, a primary developer confirms
that they know the principles in section 1 and the vulnerability classes and mitigations in section 2,
and applies them in design and review.

| Name | Role | Confirmation |
|---|---|---|
| [@kahmedsaad](https://github.com/kahmedsaad) | Project owner; product strategy and roadmap; security lead | Approval of [#44](https://github.com/ztechnium/raicentral/pull/44) |
| [@MasterMorsy](https://github.com/MasterMorsy) | Lead maintainer; main implementer; issue tracking and triage | [Confirmation on #44](https://github.com/ztechnium/raicentral/pull/44#pullrequestreview-6130089036) (2026-12-01; as the PR's author, GitHub does not allow an approval) |

Each maintainer confirms by approving the pull request that adds or changes this table; the
approval, with its date, is recorded on that pull request. A maintainer added later is listed in
the pull request they approve.
The roles are described in [MAINTAINERS.md](../../MAINTAINERS.md).
