"""Google ADK integration (dict-shaped callbacks → ACS)."""

from __future__ import annotations

from typing import Any

from rai_gateway.agent_control.domain import ControlDecision, ControlEffect
from rai_gateway.framework_integrations.base import FrameworkIntegration
from rai_gateway.framework_integrations.domain import FrameworkId, NativeFrameworkEvent


class GoogleAdkIntegration(FrameworkIntegration):
    """Maps Google ADK before_model / before_tool / transfer callbacks to ACS."""

    framework_id = FrameworkId.GOOGLE_ADK.value
    supported_events = frozenset(
        {
            "before_model_callback",
            "after_model_callback",
            "before_tool_callback",
            "after_tool_callback",
            "before_agent_transfer",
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
            "skip": not allowed,
            "allow": allowed,
            "effect": str(decision.effect).upper(),
            "reason_code": decision.reason_code,
            "message": decision.human_explanation,
            "correlation_id": event.correlation_id,
            "receipt_id": str(decision.receipt_id) if decision.receipt_id else None,
        }
