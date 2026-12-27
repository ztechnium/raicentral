# OWASP Agentic Top 10 mapping (RAI-WP14)

**Framework:** OWASP Top 10 for Agentic Applications **2026**  
**Edition:** Core engineering mapping  
**Certification claim:** **false**

This document and `rai_gateway.owasp_agentic.build_owasp_agentic_mapping()` produce an evidence-backed coverage matrix (`FULL` / `PARTIAL` / `MISSING`). They are **not** an OWASP certification, audit opinion, or penetration-test report.

## Categories (ASI01–ASI10)

| ID | Title |
|---|---|
| ASI01 | Agent Goal Hijack |
| ASI02 | Tool Misuse & Exploitation |
| ASI03 | Identity & Privilege Abuse |
| ASI04 | Agentic Supply Chain Vulnerabilities |
| ASI05 | Unexpected Code Execution (RCE) |
| ASI06 | Memory & Context Poisoning |
| ASI07 | Insecure Inter-Agent Communication |
| ASI08 | Cascading Failures |
| ASI09 | Human-Agent Trust Exploitation |
| ASI10 | Rogue Agents |

## How status is computed

1. Each category has a curated evidence plan (work packages, modules, docs).
2. Required modules are probed with `importlib`.
3. **FULL** — all required modules importable (and referenced docs present when a repo root is supplied).
4. **PARTIAL** — some related controls present; required modules still missing.
5. **MISSING** — no required evidence modules importable.

Primary evidence deps called out by the backlog: **RAI-WP11** (tamper-evident audit), **RAI-WP13** (safe red-team), **RAI-WP15** (MCP security). Mapping can start early on a WP13-only tree; categories that need WP11/WP15 stay PARTIAL/MISSING until those modules land on the same tree.

### Integrated main (post P0 merge)

Verified on `main` after WP11/WP13/WP15 landed together (`build_owasp_agentic_mapping`, certification claim still **false**):

| Status | Count |
|---|---|
| FULL | 10 (ASI01–ASI10) |
| PARTIAL | 0 |
| MISSING | 0 |

This is an engineering evidence matrix only — not an OWASP certification.

## Generate the matrix

```python
from pathlib import Path
from rai_gateway.owasp_agentic import build_owasp_agentic_mapping

report = build_owasp_agentic_mapping(repo_root=Path("."))
assert report.certification_claim is False
print(report.to_dict())
```

On a running server: `GET /v1/security/owasp-agentic` (`security:read`). `FULL` means the
controls ship in the build. It does not check whether they are switched on.

## Related

- `docs/security/POLICY_REDTEAM.md` (WP13)
- `docs/security/MCP_SECURITY.md` (WP15)
- Tamper-evident audit package `rai_gateway.audit_integrity` (WP11)
