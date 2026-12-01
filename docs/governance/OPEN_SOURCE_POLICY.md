# Open Source Policy

| | |
|---|---|
| Owner | Ztechnium, OSS Program Office |
| Applies to | RaiCentral Community Edition (control plane, Docker images, Python and TypeScript SDKs), and software Ztechnium delivers to enterprise customers through paid implementation work |
| Standards | OpenChain ISO/IEC 5230:2020 (license compliance) and ISO/IEC 18974:2023 (security assurance) |
| Version | 1.0 (draft) |
| Approved by | _TODO: name, title_ |
| Approved on | _TODO: date_ |
| Next review | 12 months after approval, and before each OpenChain conformance renewal (every 18 months) |

> **Draft.** Fields marked _TODO_ must be filled in by Ztechnium before you declare OpenChain conformance.

## 1. Purpose

Ztechnium uses, ships, and contributes to open source software. This policy makes sure that we:

1. Meet the obligations of every open source license in what we distribute.
2. Know about, and respond to, known vulnerabilities in the open source we distribute.
3. Contribute to outside projects safely and with permission.

It applies to every employee and contractor who writes, reviews, builds, or releases software in scope.

**Outbound license.** RaiCentral Community Edition is distributed under Apache-2.0. Paid enterprise work is a service and does not change that license (see [LICENSING.md](../../LICENSING.md)). Custom software delivered to a customer is a distribution too: it needs the same license review, SBOM, and compliance artifacts as a public release (§4.3, §4.4).

## 2. Roles and responsibilities

| Role | Who | Responsibilities |
|---|---|---|
| OSS Program Manager | [@kahmedsaad](https://github.com/kahmedsaad), project owner | Owns this policy, runs the program, keeps conformance current, reports to management |
| OSS Compliance Officer | _TODO_ | Reviews licenses, approves "review list" dependencies, signs off compliance artifacts for each release |
| Security Assurance Lead | [@kahmedsaad](https://github.com/kahmedsaad), security lead (backup: [@MasterMorsy](https://github.com/MasterMorsy)) | Triages vulnerability reports and dependency findings, sets severity, tracks fixes to the targets in [SECURITY.md](../../SECURITY.md) |
| Legal counsel | _TODO_ | Advises on license questions and exceptions |
| Release manager | _TODO_ | Makes sure each release has its SBOM, vulnerability report, and NOTICE file |
| Developers and reviewers | Everyone contributing | Follow [CONTRIBUTING.md](../../CONTRIBUTING.md), record the license of new dependencies, never commit code copied from a source with an unknown license |

**External contact.** Anyone can ask about open source compliance or report a security issue at [opensource@ztechnium.com](mailto:opensource@ztechnium.com). This address is published in [SECURITY.md](../../SECURITY.md) and the [README](../../README.md). The OSS Compliance Officer answers compliance questions within 10 business days. Security reports follow [SECURITY.md](../../SECURITY.md).

**Resources.** Management gives the roles above enough time and budget to do this work, and names a backup for each role. Legal advice is available when needed.

## 3. Competence and awareness

- Everyone in a role above must understand this policy, the main license families, and the vulnerability process. The OSS Program Manager records how each person meets this (training, experience, or both).
- New developers read this policy and [CONTRIBUTING.md](../../CONTRIBUTING.md) during onboarding and confirm they have done so.
- Everyone in scope repeats awareness training every 12 months. It covers: what the program is for, how they contribute to it, and what happens when it is not followed.
- Records of training and acknowledgement are kept for at least 3 years.

## 4. License compliance (ISO/IEC 5230)

### 4.1 Allowed, review, and restricted licenses

| Category | Examples | Rule |
|---|---|---|
| Allowed | MIT, BSD-2-Clause, BSD-3-Clause, Apache-2.0, ISC, PSF-2.0, Zlib, 0BSD, Unlicense, CC0-1.0, Python-2.0, BlueOak-1.0.0 | Use freely. Keep notices. |
| Review | LGPL-2.1, LGPL-3.0, MPL-2.0, EPL-2.0, CDDL-1.0, CC-BY-4.0 | Needs OSS Compliance Officer approval before merge. Usually allowed if not modified, or if changes are published. |
| Restricted | GPL-2.0, GPL-3.0, AGPL-3.0, SSPL, BUSL, Commons Clause, "non-commercial" licenses, no license at all | Not allowed without written approval from Legal. |

Dual-licensed packages may be used under any allowed license they offer. Record which license we chose.

### 4.2 Review and approval

1. A developer adding a dependency states its name, version, and license in the pull request.
2. CI builds an SBOM on every release, and reviewers check the license on every pull request that changes `uv.lock`, `pnpm-lock.yaml`, `package.json`, or `pyproject.toml`.
3. "Review" and "Restricted" licenses go to the OSS Compliance Officer, who approves, rejects, or asks for changes, and records the decision in the pull request.
4. Code copied from other projects (snippets, vendored files) follows the same rules and keeps its original copyright and license header.

### 4.3 Software bill of materials

- The [Release SBOM workflow](../../.github/workflows/release-sbom.yml) creates CycloneDX and SPDX SBOMs for the source tree and both Docker images on every published release, and attaches them to the GitHub release.
- SBOMs are kept with the release for as long as the release is available, and at least 3 years.

### 4.4 Compliance artifacts

For every release that we distribute (source archive, Docker image, PyPI or npm package), we provide:

- The [LICENSE](../../LICENSE) and [NOTICE](../../NOTICE) files for RaiCentral
- Copyright notices and license texts for third-party components, as recorded in the SBOM
- Source code, or a written offer for it, for any component whose license requires it
- The SBOM and vulnerability report

The release manager checks these are present, and the OSS Compliance Officer signs off before the release is published. Artifacts are kept for at least 3 years after the last distribution of that release.

### 4.5 Contributing to outside projects

- Employees may contribute small fixes to outside open source projects under their license, using their work account.
- New projects released by Ztechnium, or large contributions, need approval from the OSS Program Manager.
- Never contribute Ztechnium confidential code, customer data, credentials, or code you do not have the right to share.
- Follow the outside project's CLA or DCO. Company CLAs are signed only by someone authorized by Legal.

## 5. Security assurance (ISO/IEC 18974)

### 5.1 Detecting known vulnerabilities

| Control | When | Tool |
|---|---|---|
| Python dependency audit | Every pull request and push to `main` | `pip-audit` ([ci.yml](../../.github/workflows/ci.yml)) |
| JavaScript dependency audit | Every pull request and push to `main` | `pnpm audit` |
| Container image scan | Every pull request and push to `main` | Trivy |
| Static analysis | Every pull request, push, and weekly | Semgrep, CodeQL |
| Secret scanning | Every pull request and push to `main` | Gitleaks |
| Dependency updates | Weekly | Dependabot ([dependabot.yml](../../.github/dependabot.yml)) |
| Release SBOM scan | Every published release | Grype ([release-sbom.yml](../../.github/workflows/release-sbom.yml)) |
| Supply chain posture | Weekly | OpenSSF Scorecard |

New public vulnerabilities also reach us through GitHub Dependabot alerts and through reports sent under [SECURITY.md](../../SECURITY.md).

### 5.2 Handling a vulnerability

1. **Triage.** The Security Assurance Lead confirms whether RaiCentral is affected (is the vulnerable code reachable, is the component in a shipped release) and records the decision.
2. **Severity.** Score it with CVSS v3.1 or v4.0 and adjust for how RaiCentral uses the component.
3. **Fix.** Upgrade, patch, or apply a workaround within the targets in [SECURITY.md](../../SECURITY.md): critical 30 days, high 60 days, medium and low 90 days or the next release.
4. **Exceptions.** If there is no fix (for example, an unmaintained package), the Security Assurance Lead records the risk, the mitigation, and a review date. Ignored advisories in CI must have a comment that explains why, as in `ci.yml`.
5. **Verify.** Confirm the fix with the scanners above and a regression test where possible.
6. **Notify.** Publish a GitHub Security Advisory and a CHANGELOG entry. Tell affected users of supported versions.
7. **Re-check releases.** When a new vulnerability is published, check the SBOMs of all supported releases, not only `main`.

### 5.3 Records

For each vulnerability we keep: the identifier (CVE, GHSA, or PYSEC), affected components and releases, severity, decision, fix or exception, and dates. GitHub Security Advisories and the linked issues or pull requests are the record. Records are kept for at least 3 years.

## 6. Conformance

- Ztechnium self-certifies conformance with ISO/IEC 5230 and ISO/IEC 18974 through the OpenChain Project online checklists, and may later seek third-party certification.
- The OSS Program Manager reviews this program at least every 12 months, records findings, and renews conformance at least every 18 months.
- Changes to this policy go through a pull request approved by the OSS Program Manager.

## Appendix A: Mapping to the standards

| Requirement | ISO/IEC 5230 | ISO/IEC 18974 | Where it is met |
|---|---|---|---|
| Written policy | 3.1.1 | 4.1.1 | This document |
| Competence | 3.1.2 | 4.1.2 | §2, §3 |
| Awareness | 3.1.3 | 4.1.3 | §3 |
| Program scope | 3.1.4 | 4.1.4 | Header table |
| License obligations reviewed | 3.1.5 | – | §4.1, §4.2 |
| Standard vulnerability practice | – | 4.1.5 | §5 |
| External inquiries | 3.2.1 | 4.2.1 | §2, [SECURITY.md](../../SECURITY.md) |
| Program resourced | 3.2.2 | 4.2.2 | §2 |
| SBOM | 3.3.1 | 4.3.1 | §4.3, release-sbom workflow |
| License compliance / security assurance | 3.3.2 | 4.3.2 | §4.2, §5 |
| Compliance artifacts | 3.4.1 | – | §4.4 |
| Contributions | 3.5.1 | – | §4.5 |
| Conformance and duration | 3.6.1, 3.6.2 | 4.4.1, 4.4.2 | §6 |

## Appendix B: Before you self-certify

- [ ] Fill in every _TODO_ in this document and get it approved
- [ ] Name a backup for each role
- [ ] Run the first awareness training and keep the attendance record
- [ ] Publish a release so the SBOM workflow attaches its first SBOM and vulnerability report
- [ ] Enable GitHub private vulnerability reporting and Dependabot alerts on the repository
- [ ] Complete the OpenChain online self-certification for ISO/IEC 5230 and ISO/IEC 18974
