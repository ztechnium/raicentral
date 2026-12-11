"""Message policy evaluation for pre-dispatch INPUT/OUTPUT gates."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from rai_gateway.message_interception.binding import content_bytes
from rai_gateway.message_interception.domain import (
    DestinationBinding,
    MessageDecision,
    MessageInterceptionReasonCode,
    MessagePolicyVerdict,
    POLICY_EFFECT_PRECEDENCE,
)


class MessagePolicyEvaluator(Protocol):
    def evaluate(
        self,
        *,
        direction: str,
        destination: DestinationBinding,
        content: str | bytes | dict[str, Any],
        policy_context: dict[str, Any] | None = None,
    ) -> MessagePolicyVerdict:
        """Return a policy verdict for the exact message binding."""
        ...


@dataclass
class MessagePolicyRules:
    """Deterministic Core regex rules. Prefer GuardrailMessagePolicyEvaluator (WP23) for programmable providers."""

    deny_patterns: list[str] = field(default_factory=list)
    approval_patterns: list[str] = field(default_factory=list)
    allowed_destinations: set[str] | None = None  # "kind:identifier"


class RuleBasedMessagePolicyEvaluator:
    """DENY > REQUIRE_APPROVAL > ALLOW. Failures are raised to the service."""

    def __init__(self, rules: MessagePolicyRules | None = None) -> None:
        self._rules = rules or MessagePolicyRules()

    def evaluate(
        self,
        *,
        direction: str,
        destination: DestinationBinding,
        content: str | bytes | dict[str, Any],
        policy_context: dict[str, Any] | None = None,
    ) -> MessagePolicyVerdict:
        _ = direction
        ctx = policy_context or {}
        text = content_bytes(content).decode("utf-8", errors="replace")
        dest_key = f"{destination.kind}:{destination.identifier}"

        allowlist = self._rules.allowed_destinations
        if allowlist is not None and dest_key not in allowlist:
            return MessagePolicyVerdict(
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.DESTINATION_NOT_ALLOWED.value,
                human_explanation=f"Destination {dest_key} is not on the allowlist",
                matched_rule_ids=["destination.allowlist"],
                policy_snapshot={
                    "precedence": POLICY_EFFECT_PRECEDENCE,
                    "destination": dest_key,
                    "context_keys": sorted(ctx.keys()),
                },
            )

        for pattern in self._rules.deny_patterns:
            if re.search(pattern, text, flags=re.IGNORECASE):
                return MessagePolicyVerdict(
                    decision=MessageDecision.DENY.value,
                    reason_code=MessageInterceptionReasonCode.POLICY_DENIED.value,
                    human_explanation=f"Content matched deny pattern: {pattern}",
                    matched_rule_ids=[f"deny:{pattern}"],
                    policy_snapshot={
                        "precedence": POLICY_EFFECT_PRECEDENCE,
                        "matched": pattern,
                    },
                )

        for pattern in self._rules.approval_patterns:
            if re.search(pattern, text, flags=re.IGNORECASE):
                return MessagePolicyVerdict(
                    decision=MessageDecision.REQUIRE_APPROVAL.value,
                    reason_code=MessageInterceptionReasonCode.APPROVAL_REQUIRED.value,
                    human_explanation=(
                        f"Content requires human approval (pattern: {pattern})"
                    ),
                    matched_rule_ids=[f"approval:{pattern}"],
                    policy_snapshot={
                        "precedence": POLICY_EFFECT_PRECEDENCE,
                        "matched": pattern,
                    },
                )

        return MessagePolicyVerdict(
            decision=MessageDecision.ALLOW.value,
            reason_code=MessageInterceptionReasonCode.POLICY_ALLOWED.value,
            human_explanation="Message permitted by policy",
            matched_rule_ids=[],
            policy_snapshot={"precedence": POLICY_EFFECT_PRECEDENCE},
        )


class RaisingMessagePolicyEvaluator:
    """Test double: always raises to exercise fail-closed paths."""

    def evaluate(
        self,
        *,
        direction: str,
        destination: DestinationBinding,
        content: str | bytes | dict[str, Any],
        policy_context: dict[str, Any] | None = None,
    ) -> MessagePolicyVerdict:
        raise RuntimeError("simulated policy evaluator failure")
