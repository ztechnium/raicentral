"""Adapters that wire guardrails into existing Core gates."""

from __future__ import annotations

from rai_gateway.guardrails.adapters.message_policy import (
    GuardrailMessagePolicyEvaluator,
)

__all__ = ["GuardrailMessagePolicyEvaluator"]
