# Security Policy

RaiCentral Community Edition is a single-organization product, powered by [Ztechnium](https://ztechnium.com).

## Supported versions

| Version | Supported |
|---|---|
| 1.0.x (latest release and repository `main`) | Yes |
| Earlier commits (pre-1.0) | No |

Security fixes are released as 1.0.x patch releases. Security reports are welcome. A release is not a certification or a compliance attestation.

## Reporting a vulnerability

Report privately in one of two ways:

- Email [opensource@ztechnium.com](mailto:opensource@ztechnium.com)
- Use GitHub private vulnerability reporting: **Security → Report a vulnerability** on this repository

Please do not file a public GitHub issue for an unfixed vulnerability.

Include:

- What is affected (API, UI, SDK, or deployment default) and the version or commit
- Impact
- Steps to reproduce, or a proof of concept
- A suggested fix, if you have one

Reports are handled by the security lead, [@kahmedsaad](https://github.com/kahmedsaad), with [@MasterMorsy](https://github.com/MasterMorsy) as backup (see [MAINTAINERS.md](MAINTAINERS.md)).

## What happens next

| Step | Target |
|---|---|
| Acknowledge your report | 3 business days |
| Initial assessment and severity (CVSS v3.1 or v4.0) | 14 days |
| Fix released for a critical issue | 30 days |
| Fix released for a high issue | 60 days |
| Fix released for a medium or low issue | 90 days, or the next release |

We keep you updated at least every 14 days until the issue is closed. When a fix ships, we publish a GitHub Security Advisory, request a CVE where one applies, and note it under **Security** in [CHANGELOG.md](CHANGELOG.md). We credit reporters who want to be credited. Please give us until the fix is released, or 90 days, whichever comes first, before you disclose publicly.

## Vulnerabilities in dependencies

Dependencies are checked on every pull request (`pip-audit`, `pnpm audit`, Trivy, Semgrep, CodeQL) and weekly by Dependabot. Each release carries an SBOM and a vulnerability report as release assets. The same response targets apply when a known vulnerability in a third-party component affects RaiCentral. The full process is in the [Open Source Policy](docs/governance/OPEN_SOURCE_POLICY.md#5-security-assurance-isoiec-18974).

The evidence for how RaiCentral meets these commitments (secure design, cryptography, TLS, and the record of vulnerabilities and static-analysis findings fixed per release) is in [docs/security/SECURITY_ASSURANCE.md](docs/security/SECURITY_ASSURANCE.md).

## Deployment defaults

The Compose file and `.env.example` ship with local-only values (`rai_password`, `ChangeMe123!`, `dev-only-change-me`). They are for a private workstation. For anything reachable by others, start from `.env.production.example` and the `docker-compose.prod.yml` override, which require generated secrets and keep bootstrap and shared admin tokens off. See [Deploy with Docker](docs/deployment/docker.md#production-installation).

## Scope

This policy covers the control plane in this repository. The Python and TypeScript clients are maintained in their own repositories, which are the source of truth:

- Python SDK: [github.com/ztechnium/rai-python-sdk](https://github.com/ztechnium/rai-python-sdk)
- TypeScript SDK: [github.com/ztechnium/rai-typescript-sdk](https://github.com/ztechnium/rai-typescript-sdk)
