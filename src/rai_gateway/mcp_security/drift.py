"""Schema drift detection against pinned baselines."""

from __future__ import annotations

from typing import Any

from rai_gateway.mcp_security.domain import (
    McpFindingCode,
    McpFindingSeverity,
    McpSecurityFinding,
)
from rai_gateway.mcp_security.fingerprints import schema_fingerprint


def detect_schema_drift(
    *,
    tool_name: str,
    live_schema: dict[str, Any] | None,
    pinned_schema: dict[str, Any] | None,
    pinned_fingerprint: str | None = None,
    require_baseline: bool = False,
) -> list[McpSecurityFinding]:
    findings: list[McpSecurityFinding] = []
    expected_fp = pinned_fingerprint
    if pinned_schema is not None and not expected_fp:
        expected_fp = schema_fingerprint(pinned_schema)

    if expected_fp is None:
        if require_baseline:
            findings.append(
                McpSecurityFinding(
                    code=McpFindingCode.BASELINE_MISSING.value,
                    severity=McpFindingSeverity.MEDIUM.value,
                    message="No pinned schema baseline for tool; review required",
                    details={"tool_name": tool_name},
                )
            )
        return findings

    live_fp = schema_fingerprint(live_schema)
    if live_fp != expected_fp:
        findings.append(
            McpSecurityFinding(
                code=McpFindingCode.SCHEMA_DRIFT.value,
                severity=McpFindingSeverity.HIGH.value,
                message="Live tool schema fingerprint differs from pinned baseline",
                details={
                    "tool_name": tool_name,
                    "expected_fingerprint": expected_fp,
                    "live_fingerprint": live_fp,
                },
            )
        )
    return findings
