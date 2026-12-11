"""WP09 MessagePolicyEvaluator backed by programmable guardrails."""

from __future__ import annotations

from typing import Any

from rai_gateway.guardrails.domain import (
    GuardrailDecision,
    GuardrailRequest,
    GuardrailSurface,
)
from rai_gateway.guardrails.service import GuardrailService
from rai_gateway.message_interception.domain import (
    POLICY_EFFECT_PRECEDENCE,
    DestinationBinding,
    MessageDecision,
    MessageInterceptionReasonCode,
    MessagePolicyVerdict,
)
from rai_gateway.message_interception.policy import (
    MessagePolicyRules,
    RuleBasedMessagePolicyEvaluator,
)


class GuardrailMessagePolicyEvaluator:
    """Compose destination allowlist (optional) with GuardrailService."""

    def __init__(
        self,
        *,
        service: GuardrailService | None = None,
        rules: MessagePolicyRules | None = None,
        default_providers: list[str] | None = None,
    ) -> None:
        self._service = service or GuardrailService()
        self._rules = rules or MessagePolicyRules()
        self._destination = RuleBasedMessagePolicyEvaluator(self._rules)
        self._default_providers = default_providers or ["local"]

    def evaluate(
        self,
        *,
        direction: str,
        destination: DestinationBinding,
        content: str | bytes | dict[str, Any],
        policy_context: dict[str, Any] | None = None,
    ) -> MessagePolicyVerdict:
        ctx = dict(policy_context or {})
        # Destination allowlist first (same semantics as RuleBased).
        if self._rules.allowed_destinations is not None:
            dest_verdict = self._destination.evaluate(
                direction=direction,
                destination=destination,
                content=content,
                policy_context=ctx,
            )
            if dest_verdict.decision == MessageDecision.DENY.value:
                return dest_verdict

        surface = (
            GuardrailSurface.OUTPUT.value
            if direction.upper() == "OUTPUT"
            else GuardrailSurface.INPUT.value
        )
        # Allow TOOL/RAG override via policy_context.surface
        if ctx.get("surface"):
            surface = str(ctx["surface"]).upper()

        request = GuardrailRequest(
            surface=surface,
            content=content,
            categories=ctx.get("categories"),
            providers=ctx.get("providers") or self._default_providers,
            json_schema=ctx.get("json_schema"),
            rag_context=ctx.get("rag_context"),
            fail_closed=bool(ctx.get("fail_closed", True)),
            flag_as_approval=bool(ctx.get("flag_as_approval", True)),
            metadata=dict(ctx.get("guardrail_metadata") or {}),
        )
        try:
            result = self._service.evaluate(request)
        except Exception as exc:  # noqa: BLE001
            return MessagePolicyVerdict(
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.POLICY_EVALUATION_FAILED.value,
                human_explanation=f"Guardrail evaluation failed: {type(exc).__name__}",
                matched_rule_ids=["guardrail.provider_error"],
                policy_snapshot={
                    "precedence": POLICY_EFFECT_PRECEDENCE,
                    "error_type": type(exc).__name__,
                },
            )

        if result.decision == GuardrailDecision.DENY.value:
            return MessagePolicyVerdict(
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.POLICY_DENIED.value,
                human_explanation="Denied by programmable guardrails",
                matched_rule_ids=[f"guardrail:{c}" for c in result.reason_codes],
                policy_snapshot={
                    "precedence": POLICY_EFFECT_PRECEDENCE,
                    "guardrails": result.to_dict(),
                },
            )

        if result.decision == GuardrailDecision.FLAG.value and request.flag_as_approval:
            return MessagePolicyVerdict(
                decision=MessageDecision.REQUIRE_APPROVAL.value,
                reason_code=MessageInterceptionReasonCode.APPROVAL_REQUIRED.value,
                human_explanation="Flagged by programmable guardrails; approval required",
                matched_rule_ids=[f"guardrail:{c}" for c in result.reason_codes],
                policy_snapshot={
                    "precedence": POLICY_EFFECT_PRECEDENCE,
                    "guardrails": result.to_dict(),
                },
            )

        return MessagePolicyVerdict(
            decision=MessageDecision.ALLOW.value,
            reason_code=MessageInterceptionReasonCode.POLICY_ALLOWED.value,
            human_explanation="Permitted by programmable guardrails",
            matched_rule_ids=[f"guardrail:{c}" for c in result.reason_codes]
            if result.reason_codes
            else [],
            policy_snapshot={
                "precedence": POLICY_EFFECT_PRECEDENCE,
                "guardrails": result.to_dict(),
            },
        )
