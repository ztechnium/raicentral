"""Microsoft Agent Framework integration (dict-shaped middleware → ACS)."""

from __future__ import annotations

from typing import Any

from rai_gateway.agent_control.domain import ControlDecision, ControlEffect
from rai_gateway.framework_integrations.base import FrameworkIntegration
from rai_gateway.framework_integrations.domain import FrameworkId, NativeFrameworkEvent


class MicrosoftAgentIntegration(FrameworkIntegration):
    """Maps Microsoft Agent Framework middleware invoke/function/handoff to ACS."""

    framework_id = FrameworkId.MICROSOFT_AGENT.value
    supported_events = frozenset(
        {
            "before_invoke",
            "after_invoke",
            "before_function_invoke",
            "after_function_invoke",
            "before_handoff",
        }
    )

    def translate_decision(
        self,
        event: NativeFrameworkEvent,
        decision: ControlDecision,
        *,
        executable: bool,
    ) -> dict[str, Any]:
        allowed = (
            executable and str(decision.effect).upper() == ControlEffect.ALLOW.value
        )
        return {
            "framework": self.framework_id,
            "event": event.event_name,
            "terminate": not allowed,
            "allow": allowed,
            "effect": str(decision.effect).upper(),
            "reason_code": decision.reason_code,
            "message": decision.human_explanation,
            "correlation_id": event.correlation_id,
            "receipt_id": str(decision.receipt_id) if decision.receipt_id else None,
        }
