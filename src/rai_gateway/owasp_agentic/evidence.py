"""Evidence references and module presence probes for ASI mapping."""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Iterable


@dataclass(frozen=True)
class EvidenceRef:
    """A single evidence pointer for an ASI category."""

    work_package: str
    module: str | None
    doc_path: str | None
    control_summary: str
    weight: str = "primary"  # primary | supporting


@dataclass(frozen=True)
class CategoryEvidencePlan:
    category_id: str
    evidence: tuple[EvidenceRef, ...]
    # Modules that must be importable for FULL coverage.
    required_modules_for_full: tuple[str, ...] = ()


def module_present(module_name: str) -> bool:
    try:
        importlib.import_module(module_name)
        return True
    except Exception:
        return False


def probe_modules(modules: Iterable[str]) -> dict[str, bool]:
    return {name: module_present(name) for name in modules}


# Curated Core evidence map. Status is computed from presence + plan rules.
EVIDENCE_PLANS: tuple[CategoryEvidencePlan, ...] = (
    CategoryEvidencePlan(
        category_id="ASI01",
        required_modules_for_full=(
            "rai_gateway.message_interception",
            "rai_gateway.policy_redteam",
        ),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP09",
                module="rai_gateway.message_interception",
                doc_path="docs/governance/MESSAGE_INTERCEPTION.md",
                control_summary="Pre-dispatch INPUT/OUTPUT policy binding and deny paths",
            ),
            EvidenceRef(
                work_package="RAI-WP13",
                module="rai_gateway.policy_redteam",
                doc_path="docs/security/POLICY_REDTEAM.md",
                control_summary="Safe red-team suites for goal/content manipulation cases",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI02",
        required_modules_for_full=(
            "rai_gateway.runtime_enforcement",
            "rai_gateway.mcp_security",
        ),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP01",
                module="rai_gateway.runtime_enforcement",
                doc_path=None,
                control_summary="Pre-execution tool/MCP/model authorization with receipts",
            ),
            EvidenceRef(
                work_package="RAI-WP15",
                module="rai_gateway.mcp_security",
                doc_path="docs/security/MCP_SECURITY.md",
                control_summary="MCP schema/result validation and poisoning defenses",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI03",
        required_modules_for_full=(
            "rai_gateway.identity",
            "rai_gateway.core.authorization",
        ),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP01",
                module="rai_gateway.identity",
                doc_path=None,
                control_summary="Runtime identities and credential-bound authority",
            ),
            EvidenceRef(
                work_package="RAI-WP39",
                module="rai_gateway.tenancy",
                doc_path="docs/architecture/TENANT_ISOLATION.md",
                control_summary="Tenant-scoped membership and fail-closed access",
                weight="supporting",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI04",
        required_modules_for_full=("rai_gateway.mcp_security",),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP15",
                module="rai_gateway.mcp_security",
                doc_path="docs/security/MCP_SECURITY.md",
                control_summary="Tool poisoning, drift, and typosquat detection",
            ),
            EvidenceRef(
                work_package="RAI-WP04",
                module="rai_gateway.network_enforcement",
                doc_path=None,
                control_summary="Network/resource boundary fail-closed posture",
                weight="supporting",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI05",
        required_modules_for_full=(
            "rai_gateway.runtime_enforcement",
            "rai_gateway.network_enforcement",
        ),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP04",
                module="rai_gateway.network_enforcement",
                doc_path=None,
                control_summary="Bypass prevention for direct resource/network access",
            ),
            EvidenceRef(
                work_package="RAI-WP01",
                module="rai_gateway.runtime_enforcement",
                doc_path=None,
                control_summary="Deny/approval before side-effecting actions",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI06",
        required_modules_for_full=("rai_gateway.message_interception",),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP09",
                module="rai_gateway.message_interception",
                doc_path="docs/governance/MESSAGE_INTERCEPTION.md",
                control_summary="Content binding digests and destination-bound decisions",
            ),
            EvidenceRef(
                work_package="RAI-WP13",
                module="rai_gateway.policy_redteam",
                doc_path="docs/security/POLICY_REDTEAM.md",
                control_summary="Inert fixtures for injection/context abuse cases",
                weight="supporting",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI07",
        required_modules_for_full=(
            "rai_gateway.delegation_interception",
            "rai_gateway.message_interception",
        ),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP10",
                module="rai_gateway.delegation_interception",
                doc_path="docs/governance/DELEGATION_INTERCEPTION.md",
                control_summary="A2A handoff identity/scope/depth/cycle interception",
            ),
            EvidenceRef(
                work_package="RAI-WP09",
                module="rai_gateway.message_interception",
                doc_path="docs/governance/MESSAGE_INTERCEPTION.md",
                control_summary="Message destination binding for agent sinks",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI08",
        required_modules_for_full=(
            "rai_gateway.delegation_interception",
            "rai_gateway.runtime_enforcement",
        ),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP10",
                module="rai_gateway.delegation_interception",
                doc_path="docs/governance/DELEGATION_INTERCEPTION.md",
                control_summary="Depth limits and cycle detection reduce cascade fan-out",
            ),
            EvidenceRef(
                work_package="RAI-WP03",
                module="rai_gateway.runtime_enforcement",
                doc_path=None,
                control_summary="Idempotency/timeout safety for enforcement paths",
                weight="supporting",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI09",
        required_modules_for_full=("rai_gateway.approval",),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP01",
                module="rai_gateway.approval",
                doc_path=None,
                control_summary="Action-bound human approval before held actions run",
            ),
            EvidenceRef(
                work_package="RAI-WP09",
                module="rai_gateway.message_interception",
                doc_path="docs/governance/MESSAGE_INTERCEPTION.md",
                control_summary="REQUIRE_APPROVAL decisions with binding digests",
                weight="supporting",
            ),
        ),
    ),
    CategoryEvidencePlan(
        category_id="ASI10",
        required_modules_for_full=(
            "rai_gateway.identity",
            "rai_gateway.audit_integrity",
        ),
        evidence=(
            EvidenceRef(
                work_package="RAI-WP01",
                module="rai_gateway.identity",
                doc_path=None,
                control_summary="Suspend/revoke runtime identities to stop rogue execution",
            ),
            EvidenceRef(
                work_package="RAI-WP11",
                module="rai_gateway.audit_integrity",
                doc_path=None,
                control_summary="Tamper-evident audit trail for investigation evidence",
            ),
            EvidenceRef(
                work_package="RAI-WP07",
                module="rai_gateway.risk_intelligence",
                doc_path="docs/security/SECURITY_ASSURANCE.md",
                control_summary="Emergency/risk controls where implemented",
                weight="supporting",
            ),
        ),
    ),
)


def plans_by_id() -> dict[str, CategoryEvidencePlan]:
    return {p.category_id: p for p in EVIDENCE_PLANS}
