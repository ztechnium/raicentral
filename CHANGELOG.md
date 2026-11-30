# Changelog

All notable changes to the RaiCentral control plane are documented in this file.
The Python and TypeScript SDKs keep their own changelogs in `packages/`.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Every published release also carries a software bill of materials (CycloneDX and SPDX)
and a vulnerability report as release assets. See the
[Open Source Policy](docs/governance/OPEN_SOURCE_POLICY.md).

## [Unreleased]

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

No version of the control plane has been tagged yet. The first release will be
`0.1.0`, the version in `pyproject.toml` and `control-plane-ui/package.json`, and
will take the entries above.

[Unreleased]: https://github.com/ztechnium/raicentral/commits/main
