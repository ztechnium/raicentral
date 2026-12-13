"""Contract helpers for native framework integrations (no-bypass proofs)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable
from uuid import uuid4

from rai_gateway.agent_control.authority import finalize_authoritative_decision
from rai_gateway.agent_control.domain import (
    ControlDecision,
    ControlEffect,
    ControlOperation,
    ControlRequest,
)
from rai_gateway.agent_control.spec import ACS_VERSION
from rai_gateway.framework_integrations.base import (
    FrameworkIntegration,
    StaticToolAuthorizer,
)
from rai_gateway.framework_integrations.bypass import BypassAttemptError
from rai_gateway.framework_integrations.domain import (
    FrameworkId,
    NativeEventKind,
    NativeFrameworkEvent,
)
from rai_gateway.framework_integrations.registry import (
    create_framework_integration,
    list_framework_capabilities,
)


@dataclass
class ScriptedControlEvaluator:
    """Deterministic ACS evaluator for contract tests (no DB)."""

    message_effect: str = ControlEffect.ALLOW.value
    handoff_effect: str = ControlEffect.ALLOW.value
    tool_passthrough: bool = True
    calls: list[ControlRequest] = field(default_factory=list)

    def evaluate(self, request: ControlRequest) -> ControlDecision:
        self.calls.append(request)
        op = str(request.operation or "").upper()
        if op == ControlOperation.MESSAGE.value:
            effect = self.message_effect
            allowed = effect == ControlEffect.ALLOW.value
            return finalize_authoritative_decision(
                allowed=allowed,
                effect=effect,
                reason_code="CONTRACT_MESSAGE",
                human_explanation="scripted message decision",
                acs_version=ACS_VERSION,
                operation=op,
                receipt_id=uuid4() if allowed else uuid4(),
                client_hint=request.client_hint,
            )
        if op == ControlOperation.HANDOFF.value:
            effect = self.handoff_effect
            allowed = effect == ControlEffect.ALLOW.value
            return finalize_authoritative_decision(
                allowed=allowed,
                effect=effect,
                reason_code="CONTRACT_HANDOFF",
                human_explanation="scripted handoff decision",
                acs_version=ACS_VERSION,
                operation=op,
                receipt_id=uuid4(),
                client_hint=request.client_hint,
            )
        if op == ControlOperation.TOOL_HOOK.value:
            effect = (
                request.tool_authoritative_effect or ControlEffect.DENY.value
            ).upper()
            if request.tool_authoritative_allowed is None:
                allowed = effect == ControlEffect.ALLOW.value
            else:
                allowed = bool(request.tool_authoritative_allowed)
            if not self.tool_passthrough:
                effect = ControlEffect.DENY.value
                allowed = False
            return finalize_authoritative_decision(
                allowed=allowed,
                effect=effect,
                reason_code=request.tool_reason_code or "CONTRACT_TOOL",
                human_explanation="scripted tool decision",
                acs_version=ACS_VERSION,
                operation=op,
                receipt_id=request.tool_receipt_id or uuid4(),
                client_hint=request.client_hint,
                details=dict(request.attributes or {}),
            )
        return finalize_authoritative_decision(
            allowed=False,
            effect=ControlEffect.DENY.value,
            reason_code="CONTRACT_UNSUPPORTED",
            human_explanation="unsupported operation",
            acs_version=ACS_VERSION,
            operation=op or "UNKNOWN",
            client_hint=request.client_hint,
        )


# Canonical event names per framework for MESSAGE / TOOL / HANDOFF contracts.
_EVENT_MAP: dict[str, dict[str, str]] = {
    FrameworkId.OPENAI_AGENTS.value: {
        NativeEventKind.MESSAGE.value: "input_guardrail",
        NativeEventKind.TOOL.value: "before_tool_call",
        NativeEventKind.HANDOFF.value: "agent_handoff",
    },
    FrameworkId.LANGGRAPH.value: {
        NativeEventKind.MESSAGE.value: "before_model",
        NativeEventKind.TOOL.value: "before_tool",
        NativeEventKind.HANDOFF.value: "before_send",
    },
    FrameworkId.GOOGLE_ADK.value: {
        NativeEventKind.MESSAGE.value: "before_model_callback",
        NativeEventKind.TOOL.value: "before_tool_callback",
        NativeEventKind.HANDOFF.value: "before_agent_transfer",
    },
    FrameworkId.CREWAI.value: {
        NativeEventKind.MESSAGE.value: "before_llm_call",
        NativeEventKind.TOOL.value: "before_tool_call",
        NativeEventKind.HANDOFF.value: "before_delegation",
    },
    FrameworkId.MICROSOFT_AGENT.value: {
        NativeEventKind.MESSAGE.value: "before_invoke",
        NativeEventKind.TOOL.value: "before_function_invoke",
        NativeEventKind.HANDOFF.value: "before_handoff",
    },
}


def build_contract_event(
    framework: str,
    kind: str,
    *,
    correlation_id: str | None = None,
    payload: dict[str, Any] | None = None,
    client_preferred_effect: str | None = None,
) -> NativeFrameworkEvent:
    events = _EVENT_MAP[framework]
    return NativeFrameworkEvent(
        framework=framework,
        kind=kind,
        event_name=events[kind],
        correlation_id=correlation_id or f"cid-{uuid4()}",
        payload=dict(payload or {}),
        client_preferred_effect=client_preferred_effect,
    )


def run_no_bypass_contracts_for_framework(framework: str) -> list[str]:
    """Run core no-bypass contracts; returns list of assertion labels that passed."""
    passed: list[str] = []
    sender = uuid4()
    receiver = uuid4()

    # 1) TOOL DENY blocks execute
    evaluator = ScriptedControlEvaluator()
    integration = create_framework_integration(
        framework,
        evaluator,
        tool_authorizer=StaticToolAuthorizer(default_effect=ControlEffect.DENY.value),
    )
    tool_deny = build_contract_event(
        framework,
        NativeEventKind.TOOL.value,
        payload={"tool": "exfiltrate", "parameters": {"target": "x"}},
        client_preferred_effect=ControlEffect.ALLOW.value,
    )
    decision = integration.authorize(tool_deny)
    assert decision.allowed is False
    assert decision.executable is False
    assert decision.client_hint_ignored is True
    try:
        integration.assert_executable(tool_deny.correlation_id, action="tool")
        raise AssertionError("expected BypassAttemptError after TOOL DENY")
    except BypassAttemptError:
        pass
    passed.append(f"{framework}:tool_deny_blocks_execute")

    # 2) MESSAGE DENY blocks dispatch
    evaluator = ScriptedControlEvaluator(message_effect=ControlEffect.DENY.value)
    integration = create_framework_integration(framework, evaluator)
    msg_deny = build_contract_event(
        framework,
        NativeEventKind.MESSAGE.value,
        payload={"content": "secret", "model": "demo"},
        client_preferred_effect=ControlEffect.ALLOW.value,
    )
    decision = integration.authorize(msg_deny)
    assert decision.allowed is False
    assert decision.executable is False
    assert decision.client_hint_ignored is True
    try:
        integration.assert_executable(msg_deny.correlation_id, action="dispatch")
        raise AssertionError("expected BypassAttemptError after MESSAGE DENY")
    except BypassAttemptError:
        pass
    passed.append(f"{framework}:message_deny_blocks_dispatch")

    # 3) HANDOFF DENY blocks transfer
    evaluator = ScriptedControlEvaluator(handoff_effect=ControlEffect.DENY.value)
    integration = create_framework_integration(framework, evaluator)
    handoff_deny = build_contract_event(
        framework,
        NativeEventKind.HANDOFF.value,
        payload={
            "sender_identity_id": str(sender),
            "receiver_identity_id": str(receiver),
            "requested_scope": {"tools": ["read"]},
        },
        client_preferred_effect=ControlEffect.ALLOW.value,
    )
    decision = integration.authorize(handoff_deny)
    assert decision.allowed is False
    assert decision.executable is False
    assert decision.client_hint_ignored is True
    try:
        integration.assert_executable(handoff_deny.correlation_id, action="handoff")
        raise AssertionError("expected BypassAttemptError after HANDOFF DENY")
    except BypassAttemptError:
        pass
    passed.append(f"{framework}:handoff_deny_blocks_transfer")

    # 4) ALLOW then execute; execute-without-authorize fails
    evaluator = ScriptedControlEvaluator()
    integration = create_framework_integration(
        framework,
        evaluator,
        tool_authorizer=StaticToolAuthorizer(
            allow_tools=frozenset({"safe_tool"}),
            default_effect=ControlEffect.DENY.value,
        ),
    )
    orphan = f"orphan-{uuid4()}"
    try:
        integration.assert_executable(orphan, action="tool")
        raise AssertionError("expected BypassAttemptError without authorize")
    except BypassAttemptError:
        pass
    passed.append(f"{framework}:execute_without_authorize_fails")

    tool_allow = build_contract_event(
        framework,
        NativeEventKind.TOOL.value,
        payload={"tool": "safe_tool", "parameters": {}},
    )
    decision = integration.authorize(tool_allow)
    assert decision.allowed is True
    assert decision.executable is True
    integration.assert_executable(tool_allow.correlation_id, action="tool")
    passed.append(f"{framework}:allow_then_execute")

    # 5) Unsupported event fails closed
    bad = NativeFrameworkEvent(
        framework=framework,
        kind=NativeEventKind.TOOL.value,
        event_name="not_a_real_hook",
        correlation_id=f"bad-{uuid4()}",
        payload={"tool": "x"},
    )
    decision = integration.authorize(bad)
    assert decision.allowed is False
    assert decision.executable is False
    passed.append(f"{framework}:unsupported_event_fail_closed")

    return passed


def run_all_framework_contracts() -> dict[str, list[str]]:
    results: dict[str, list[str]] = {}
    for cap in list_framework_capabilities():
        results[cap.framework] = run_no_bypass_contracts_for_framework(cap.framework)
    return results


def integration_factory(
    framework: str,
) -> Callable[[], FrameworkIntegration]:
    def _factory() -> FrameworkIntegration:
        return create_framework_integration(framework, ScriptedControlEvaluator())

    return _factory
