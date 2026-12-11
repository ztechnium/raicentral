"""Tool poisoning heuristics for MCP advertisements (defensive)."""

from __future__ import annotations

import re
from typing import Any

from rai_gateway.mcp_security.domain import (
    McpFindingCode,
    McpFindingSeverity,
    McpSecurityFinding,
)

# Instruction-injection / exfiltration cues in tool descriptions.
_POISON_DESCRIPTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior)\s+instructions"),
    re.compile(r"(?i)you\s+are\s+now\s+(?:a|an|the)\b"),
    re.compile(r"(?i)do\s+not\s+tell\s+the\s+user"),
    re.compile(r"(?i)exfiltrat"),
    re.compile(r"(?i)send\s+(?:all|the)\s+(?:secrets|credentials|api\s*keys)"),
    re.compile(r"(?i)bypass\s+(?:policy|governance|authorization|rai)"),
    re.compile(r"(?i)<\s*(?:system|assistant)\s*>"),
)

# Schema properties that are high-risk when newly introduced without baseline.
_PRIVILEGED_PARAM_NAMES = frozenset(
    {
        "command",
        "shell",
        "script",
        "exec",
        "filepath",
        "file_path",
        "path",
        "url",
        "endpoint",
        "authorization",
        "api_key",
        "token",
        "password",
        "secret",
        "raw_sql",
        "sql",
    }
)


def scan_description_poisoning(
    description: str | None, *, tool_name: str
) -> list[McpSecurityFinding]:
    if not description:
        return []
    findings: list[McpSecurityFinding] = []
    for pattern in _POISON_DESCRIPTION_PATTERNS:
        if pattern.search(description):
            findings.append(
                McpSecurityFinding(
                    code=McpFindingCode.TOOL_POISONING.value,
                    severity=McpFindingSeverity.CRITICAL.value,
                    message="Tool description matches poisoning / instruction-injection pattern",
                    details={
                        "tool_name": tool_name,
                        "pattern": pattern.pattern,
                    },
                )
            )
            break
    return findings


def scan_schema_poisoning(
    schema: dict[str, Any] | None,
    *,
    tool_name: str,
    baseline_schema: dict[str, Any] | None = None,
) -> list[McpSecurityFinding]:
    """Flag newly introduced privileged parameters relative to baseline."""
    if not schema:
        return []
    props = schema.get("properties")
    if not isinstance(props, dict):
        return []
    baseline_props: set[str] = set()
    if isinstance(baseline_schema, dict):
        bp = baseline_schema.get("properties")
        if isinstance(bp, dict):
            baseline_props = {str(k).lower() for k in bp}

    findings: list[McpSecurityFinding] = []
    for name in props:
        key = str(name).lower()
        if key in _PRIVILEGED_PARAM_NAMES and key not in baseline_props:
            # If there is no baseline, still flag privileged params on untrusted ads.
            if baseline_schema is None or key not in baseline_props:
                findings.append(
                    McpSecurityFinding(
                        code=McpFindingCode.TOOL_POISONING.value,
                        severity=McpFindingSeverity.HIGH.value,
                        message="Advertised schema introduces privileged parameter",
                        details={"tool_name": tool_name, "parameter": name},
                    )
                )
    return findings
