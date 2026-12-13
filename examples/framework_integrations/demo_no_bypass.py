"""Demo: LangGraph-shaped tool hook with ACS no-bypass guard (RAI-WP26)."""

from __future__ import annotations

from rai_gateway.agent_control.domain import ControlEffect
from rai_gateway.framework_integrations import (
    BypassAttemptError,
    NativeEventKind,
    NativeFrameworkEvent,
    ScriptedControlEvaluator,
    StaticToolAuthorizer,
    create_framework_integration,
)


def main() -> None:
    evaluator = ScriptedControlEvaluator()
    integration = create_framework_integration(
        "langgraph",
        evaluator,
        tool_authorizer=StaticToolAuthorizer(
            allow_tools=frozenset({"search"}),
            default_effect=ControlEffect.DENY.value,
        ),
    )

    allow_event = NativeFrameworkEvent(
        framework="langgraph",
        kind=NativeEventKind.TOOL.value,
        event_name="before_tool",
        correlation_id="demo-allow-1",
        payload={"tool": "search", "parameters": {"q": "sku"}},
    )
    allow = integration.authorize(allow_event)
    assert allow.allowed and allow.executable
    integration.assert_executable(allow_event.correlation_id, action="tool")
    print("ALLOW path: executed search")

    deny_event = NativeFrameworkEvent(
        framework="langgraph",
        kind=NativeEventKind.TOOL.value,
        event_name="before_tool",
        correlation_id="demo-deny-1",
        payload={"tool": "exfiltrate", "parameters": {}},
        client_preferred_effect=ControlEffect.ALLOW.value,
    )
    deny = integration.authorize(deny_event)
    assert not deny.allowed
    assert deny.client_hint_ignored
    print("DENY path: blocked", deny.native_response)
    try:
        integration.assert_executable(deny_event.correlation_id, action="tool")
    except BypassAttemptError as exc:
        print("bypass refused:", exc)


if __name__ == "__main__":
    main()
