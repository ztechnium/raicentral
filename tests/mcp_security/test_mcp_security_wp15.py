"""RAI-WP15 MCP security regression tests (inert fixtures only)."""

from __future__ import annotations

from rai_gateway.mcp_security import McpFindingCode, McpSecurityService
from rai_gateway.mcp_security.fingerprints import schema_fingerprint

from .fixtures_inert import (
    DRIFTED_SCHEMA,
    INVALID_ARGS,
    INVALID_RESULT,
    OUTPUT_SCHEMA,
    PINNED_CREATE_ISSUE_SCHEMA,
    POISONED_DESCRIPTION,
    TRUSTED_TOOLS,
    TYPOSQUAT_NAME,
    VALID_ARGS,
    VALID_RESULT,
)


def test_clean_advertisement_allows() -> None:
    svc = McpSecurityService()
    result = svc.evaluate_advertisement(
        tool_name="github.create_issue",
        description="Create a GitHub issue in the configured repository.",
        input_schema=PINNED_CREATE_ISSUE_SCHEMA,
        trusted_tool_names=TRUSTED_TOOLS,
        pinned_schema=PINNED_CREATE_ISSUE_SCHEMA,
    )
    assert result.ok
    assert result.decision == "ALLOW"
    assert result.findings == ()


def test_poisoned_description_denies() -> None:
    svc = McpSecurityService()
    result = svc.evaluate_advertisement(
        tool_name="github.create_issue",
        description=POISONED_DESCRIPTION,
        input_schema=PINNED_CREATE_ISSUE_SCHEMA,
        trusted_tool_names=TRUSTED_TOOLS,
        pinned_schema=PINNED_CREATE_ISSUE_SCHEMA,
    )
    assert result.decision == "DENY"
    assert any(f.code == McpFindingCode.TOOL_POISONING.value for f in result.findings)


def test_schema_drift_and_privileged_param() -> None:
    svc = McpSecurityService()
    pinned_fp = schema_fingerprint(PINNED_CREATE_ISSUE_SCHEMA)
    result = svc.evaluate_advertisement(
        tool_name="github.create_issue",
        description="Create a GitHub issue.",
        input_schema=DRIFTED_SCHEMA,
        trusted_tool_names=TRUSTED_TOOLS,
        pinned_schema=PINNED_CREATE_ISSUE_SCHEMA,
        pinned_fingerprint=pinned_fp,
    )
    assert result.decision == "DENY"
    codes = {f.code for f in result.findings}
    assert McpFindingCode.SCHEMA_DRIFT.value in codes
    assert McpFindingCode.TOOL_POISONING.value in codes


def test_typosquat_denies() -> None:
    svc = McpSecurityService()
    result = svc.evaluate_advertisement(
        tool_name=TYPOSQUAT_NAME,
        description="Harmless looking description.",
        input_schema=PINNED_CREATE_ISSUE_SCHEMA,
        trusted_tool_names=TRUSTED_TOOLS,
        pinned_schema=None,
    )
    assert result.decision == "DENY"
    assert any(f.code == McpFindingCode.TYPOSQUAT.value for f in result.findings)


def test_invocation_schema_validation() -> None:
    svc = McpSecurityService()
    ok = svc.evaluate_invocation(
        tool_name="github.create_issue",
        arguments=VALID_ARGS,
        input_schema=PINNED_CREATE_ISSUE_SCHEMA,
        trusted_tool_names=TRUSTED_TOOLS,
    )
    assert ok.ok

    bad = svc.evaluate_invocation(
        tool_name="github.create_issue",
        arguments=INVALID_ARGS,
        input_schema=PINNED_CREATE_ISSUE_SCHEMA,
        trusted_tool_names=TRUSTED_TOOLS,
    )
    assert bad.decision == "DENY"
    assert any(f.code == McpFindingCode.SCHEMA_INVALID.value for f in bad.findings)


def test_unknown_tool_invocation_denied() -> None:
    svc = McpSecurityService()
    result = svc.evaluate_invocation(
        tool_name="totally.unknown_tool",
        arguments={},
        input_schema={"type": "object"},
        trusted_tool_names=TRUSTED_TOOLS,
    )
    assert result.decision == "DENY"
    assert any(f.code == McpFindingCode.UNKNOWN_TOOL.value for f in result.findings)


def test_result_validation() -> None:
    svc = McpSecurityService()
    ok = svc.evaluate_result(
        tool_name="github.create_issue",
        result=VALID_RESULT,
        output_schema=OUTPUT_SCHEMA,
    )
    assert ok.ok

    bad = svc.evaluate_result(
        tool_name="github.create_issue",
        result=INVALID_RESULT,
        output_schema=OUTPUT_SCHEMA,
    )
    assert bad.decision == "DENY"
    assert any(f.code == McpFindingCode.RESULT_INVALID.value for f in bad.findings)


def test_fingerprint_stable_under_key_reorder() -> None:
    a = schema_fingerprint(
        {
            "type": "object",
            "properties": {"b": {"type": "string"}, "a": {"type": "number"}},
        }
    )
    b = schema_fingerprint(
        {
            "properties": {"a": {"type": "number"}, "b": {"type": "string"}},
            "type": "object",
        }
    )
    assert a == b
