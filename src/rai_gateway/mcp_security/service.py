"""MCP security evaluation service (RAI-WP15)."""

from __future__ import annotations

from typing import Any, Iterable

from rai_gateway.mcp_security.domain import (
    McpFindingCode,
    McpFindingSeverity,
    McpSecurityEvaluation,
    McpSecurityFinding,
    decide_from_findings,
)
from rai_gateway.mcp_security.drift import detect_schema_drift
from rai_gateway.mcp_security.poisoning import (
    scan_description_poisoning,
    scan_schema_poisoning,
)
from rai_gateway.mcp_security.schema_validate import validate_against_schema
from rai_gateway.mcp_security.typosquat import find_typosquat


class McpSecurityService:
    """Defensive evaluation of MCP tool ads, invocations, and results."""

    def evaluate_advertisement(
        self,
        *,
        tool_name: str,
        description: str | None,
        input_schema: dict[str, Any] | None,
        trusted_tool_names: Iterable[str],
        pinned_schema: dict[str, Any] | None = None,
        pinned_fingerprint: str | None = None,
        require_baseline: bool = False,
    ) -> McpSecurityEvaluation:
        findings: list[McpSecurityFinding] = []
        findings.extend(
            scan_description_poisoning(description, tool_name=tool_name)
        )
        findings.extend(
            scan_schema_poisoning(
                input_schema,
                tool_name=tool_name,
                baseline_schema=pinned_schema,
            )
        )
        findings.extend(
            detect_schema_drift(
                tool_name=tool_name,
                live_schema=input_schema,
                pinned_schema=pinned_schema,
                pinned_fingerprint=pinned_fingerprint,
                require_baseline=require_baseline,
            )
        )
        typo = find_typosquat(tool_name, list(trusted_tool_names))
        if typo is not None:
            findings.append(typo)

        return McpSecurityEvaluation(
            decision=decide_from_findings(findings),
            findings=tuple(findings),
            tool_key=tool_name,
        )

    def evaluate_invocation(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any] | None,
        input_schema: dict[str, Any] | None,
        trusted_tool_names: Iterable[str] | None = None,
    ) -> McpSecurityEvaluation:
        findings: list[McpSecurityFinding] = []
        trusted = list(trusted_tool_names or [])
        if trusted:
            normalized = {
                t.strip().lower() for t in trusted if isinstance(t, str) and t.strip()
            }
            if tool_name.strip().lower() not in normalized:
                # Exact unknown vs typosquat
                typo = find_typosquat(tool_name, trusted)
                if typo is not None:
                    findings.append(typo)
                else:
                    findings.append(
                        McpSecurityFinding(
                            code=McpFindingCode.UNKNOWN_TOOL.value,
                            severity=McpFindingSeverity.HIGH.value,
                            message="Tool is not in the trusted catalog",
                            details={"tool_name": tool_name},
                        )
                    )

        errors = validate_against_schema(arguments or {}, input_schema)
        if errors:
            findings.append(
                McpSecurityFinding(
                    code=McpFindingCode.SCHEMA_INVALID.value,
                    severity=McpFindingSeverity.HIGH.value,
                    message="Tool arguments failed schema validation",
                    details={"tool_name": tool_name, "errors": errors},
                )
            )
        return McpSecurityEvaluation(
            decision=decide_from_findings(findings),
            findings=tuple(findings),
            tool_key=tool_name,
        )

    def evaluate_result(
        self,
        *,
        tool_name: str,
        result: Any,
        output_schema: dict[str, Any] | None,
    ) -> McpSecurityEvaluation:
        findings: list[McpSecurityFinding] = []
        if output_schema is None:
            return McpSecurityEvaluation(
                decision="ALLOW",
                findings=(),
                tool_key=tool_name,
            )
        errors = validate_against_schema(result, output_schema)
        if errors:
            findings.append(
                McpSecurityFinding(
                    code=McpFindingCode.RESULT_INVALID.value,
                    severity=McpFindingSeverity.HIGH.value,
                    message="Tool result failed schema validation",
                    details={"tool_name": tool_name, "errors": errors},
                )
            )
        return McpSecurityEvaluation(
            decision=decide_from_findings(findings),
            findings=tuple(findings),
            tool_key=tool_name,
        )
