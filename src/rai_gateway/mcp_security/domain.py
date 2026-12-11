"""Domain types for MCP security evaluation (RAI-WP15)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class McpSecurityDecision(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRE_REVIEW = "REQUIRE_REVIEW"


class McpFindingCode(StrEnum):
    TOOL_POISONING = "TOOL_POISONING"
    SCHEMA_DRIFT = "SCHEMA_DRIFT"
    TYPOSQUAT = "TYPOSQUAT"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    RESULT_INVALID = "RESULT_INVALID"
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    BASELINE_MISSING = "BASELINE_MISSING"


class McpFindingSeverity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True)
class McpSecurityFinding:
    code: str
    severity: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class McpSecurityEvaluation:
    decision: str
    findings: tuple[McpSecurityFinding, ...] = ()
    tool_key: str | None = None

    @property
    def ok(self) -> bool:
        return self.decision == McpSecurityDecision.ALLOW.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "tool_key": self.tool_key,
            "findings": [
                {
                    "code": f.code,
                    "severity": f.severity,
                    "message": f.message,
                    "details": f.details,
                }
                for f in self.findings
            ],
        }


def decide_from_findings(
    findings: list[McpSecurityFinding],
) -> str:
    """DENY on HIGH/CRITICAL; REQUIRE_REVIEW on MEDIUM; else ALLOW."""
    if any(
        f.severity
        in (McpFindingSeverity.HIGH.value, McpFindingSeverity.CRITICAL.value)
        for f in findings
    ):
        return McpSecurityDecision.DENY.value
    if any(f.severity == McpFindingSeverity.MEDIUM.value for f in findings):
        return McpSecurityDecision.REQUIRE_REVIEW.value
    return McpSecurityDecision.ALLOW.value
