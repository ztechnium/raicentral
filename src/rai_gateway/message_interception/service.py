"""Mandatory message interception service (RAI-WP09)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from rai_gateway.message_interception.binding import (
    bind_content,
    binding_digest,
    destination_digest,
)
from rai_gateway.message_interception.domain import (
    ContentCaptureMode,
    MessageDecision,
    MessageDirection,
    MessageInterceptionReasonCode,
    MessageInterceptionRequest,
    MessageInterceptionResult,
    MessagePolicyVerdict,
)
from rai_gateway.message_interception.policy import (
    MessagePolicyEvaluator,
    RuleBasedMessagePolicyEvaluator,
)
from rai_gateway.models.message_interception import (
    MessageInterceptionApproval,
    MessageInterceptionReceipt,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MessageInterceptionService:
    """Core gate: every INPUT/OUTPUT path must obtain a decision + receipt."""

    def __init__(
        self,
        db: Session,
        *,
        evaluator: MessagePolicyEvaluator | None = None,
        ai_system_id: UUID | None = None,
    ) -> None:
        self._db = db
        # Selects the AI system's guardrail overrides; None = organization settings.
        self._ai_system_id = ai_system_id
        self._evaluator = evaluator or RuleBasedMessagePolicyEvaluator()

    def intercept_input(
        self, request: MessageInterceptionRequest
    ) -> MessageInterceptionResult:
        return self._intercept(request, expected_direction=MessageDirection.INPUT.value)

    def intercept_output(
        self, request: MessageInterceptionRequest
    ) -> MessageInterceptionResult:
        return self._intercept(
            request, expected_direction=MessageDirection.OUTPUT.value
        )

    def grant_approval(self, approval_id: UUID) -> MessageInterceptionApproval:
        row = (
            self._db.query(MessageInterceptionApproval)
            .filter(MessageInterceptionApproval.id == approval_id)
            .one_or_none()
        )
        if row is None:
            raise KeyError("approval not found")
        if row.status == "REJECTED":
            raise ValueError("approval already rejected")
        row.status = "GRANTED"
        row.decided_at = _utcnow()
        self._db.flush()
        return row

    def reject_approval(self, approval_id: UUID) -> MessageInterceptionApproval:
        row = (
            self._db.query(MessageInterceptionApproval)
            .filter(MessageInterceptionApproval.id == approval_id)
            .one_or_none()
        )
        if row is None:
            raise KeyError("approval not found")
        row.status = "REJECTED"
        row.decided_at = _utcnow()
        self._db.flush()
        return row

    def resume_with_approval(
        self, request: MessageInterceptionRequest
    ) -> MessageInterceptionResult:
        """Re-evaluate with an approval that must match the current binding."""
        content = bind_content(
            request.content,
            media_type=request.media_type,
            capture_mode=ContentCaptureMode.HASH_ONLY.value,
        )
        dest_digest = destination_digest(request.destination)
        bind = binding_digest(
            direction=request.direction,
            destination=request.destination,
            content=content,
        )

        if request.approval_id is None:
            return self._persist_result(
                request=request,
                content=content,
                dest_digest=dest_digest,
                bind=bind,
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.APPROVAL_NOT_FOUND.value,
                human_explanation="Approval id required to resume interception",
                allowed=False,
                matched_rule_ids=[],
                policy_snapshot={},
                approval_id=None,
            )

        approval = (
            self._db.query(MessageInterceptionApproval)
            .filter(MessageInterceptionApproval.id == request.approval_id)
            .one_or_none()
        )
        if approval is None:
            return self._persist_result(
                request=request,
                content=content,
                dest_digest=dest_digest,
                bind=bind,
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.APPROVAL_NOT_FOUND.value,
                human_explanation="Approval record not found",
                allowed=False,
                matched_rule_ids=[],
                policy_snapshot={},
                approval_id=request.approval_id,
            )

        requested = (
            self.get_receipt(approval.request_receipt_id)
            if approval.request_receipt_id
            else None
        )
        if requested is not None and requested.actor_ref != request.actor_ref:
            return self._persist_result(
                request=request,
                content=content,
                dest_digest=dest_digest,
                bind=bind,
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.APPROVAL_BINDING_MISMATCH.value,
                human_explanation="Approval was requested by a different actor",
                allowed=False,
                matched_rule_ids=[],
                policy_snapshot={},
                approval_id=approval.id,
            )

        if approval.binding_digest != bind:
            return self._persist_result(
                request=request,
                content=content,
                dest_digest=dest_digest,
                bind=bind,
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.APPROVAL_BINDING_MISMATCH.value,
                human_explanation=(
                    "Approval does not bind to this destination/content digest"
                ),
                allowed=False,
                matched_rule_ids=[],
                policy_snapshot={
                    "expected_binding": approval.binding_digest,
                    "actual_binding": bind,
                },
                approval_id=approval.id,
            )

        if approval.status == "REJECTED":
            return self._persist_result(
                request=request,
                content=content,
                dest_digest=dest_digest,
                bind=bind,
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.APPROVAL_REJECTED.value,
                human_explanation="Approval was rejected",
                allowed=False,
                matched_rule_ids=[],
                policy_snapshot={},
                approval_id=approval.id,
            )

        if approval.status != "GRANTED":
            return self._persist_result(
                request=request,
                content=content,
                dest_digest=dest_digest,
                bind=bind,
                decision=MessageDecision.REQUIRE_APPROVAL.value,
                reason_code=MessageInterceptionReasonCode.APPROVAL_PENDING.value,
                human_explanation="Approval is still pending",
                allowed=False,
                matched_rule_ids=[],
                policy_snapshot={},
                approval_id=approval.id,
            )

        verdict = MessagePolicyVerdict(
            decision=MessageDecision.ALLOW.value,
            reason_code=MessageInterceptionReasonCode.APPROVAL_GRANTED.value,
            human_explanation="Message allowed after binding-matched approval",
            policy_snapshot={"approval_id": str(approval.id)},
        )
        try:
            # An approval answers the approval rule. It does not lift a guardrail
            # or a deny rule that applies now.
            current = self._evaluator.evaluate(
                direction=request.direction,
                destination=request.destination,
                content=request.content,
                policy_context=request.policy_context,
            )
            if current.decision == MessageDecision.DENY.value:
                verdict = current
            else:
                verdict = self._apply_guardrails(request, verdict)
        except Exception as exc:  # fail closed
            verdict = MessagePolicyVerdict(
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.POLICY_EVALUATION_FAILED.value,
                human_explanation=f"Policy evaluation failed: {type(exc).__name__}",
                policy_snapshot={"error": type(exc).__name__},
            )
        return self._persist_result(
            request=request,
            content=content,
            dest_digest=dest_digest,
            bind=bind,
            decision=verdict.decision,
            reason_code=verdict.reason_code,
            human_explanation=verdict.human_explanation,
            allowed=verdict.decision == MessageDecision.ALLOW.value,
            matched_rule_ids=list(verdict.matched_rule_ids),
            policy_snapshot=dict(verdict.policy_snapshot),
            approval_id=approval.id,
        )

    def get_receipt(self, receipt_id: UUID) -> MessageInterceptionReceipt | None:
        return (
            self._db.query(MessageInterceptionReceipt)
            .filter(MessageInterceptionReceipt.id == receipt_id)
            .one_or_none()
        )

    def _intercept(
        self,
        request: MessageInterceptionRequest,
        *,
        expected_direction: str,
    ) -> MessageInterceptionResult:
        if request.direction != expected_direction:
            raise ValueError(
                f"direction must be {expected_direction}, got {request.direction}"
            )

        content = bind_content(
            request.content,
            media_type=request.media_type,
            capture_mode=ContentCaptureMode.HASH_ONLY.value,
        )
        dest_digest = destination_digest(request.destination)
        bind = binding_digest(
            direction=request.direction,
            destination=request.destination,
            content=content,
        )

        # If caller already has a granted approval for this exact binding, allow.
        if request.approval_id is not None:
            return self.resume_with_approval(request)

        try:
            verdict = self._evaluator.evaluate(
                direction=request.direction,
                destination=request.destination,
                content=request.content,
                policy_context=request.policy_context,
            )
            if verdict.decision != MessageDecision.DENY.value:
                verdict = self._apply_guardrails(request, verdict)
        except Exception as exc:  # fail closed — never silent allow
            return self._persist_result(
                request=request,
                content=content,
                dest_digest=dest_digest,
                bind=bind,
                decision=MessageDecision.DENY.value,
                reason_code=MessageInterceptionReasonCode.POLICY_EVALUATION_FAILED.value,
                human_explanation=f"Policy evaluation failed: {exc}",
                allowed=False,
                matched_rule_ids=[],
                policy_snapshot={"error": type(exc).__name__},
                approval_id=None,
            )

        approval_id: UUID | None = None
        allowed = verdict.decision == MessageDecision.ALLOW.value

        if verdict.decision == MessageDecision.REQUIRE_APPROVAL.value:
            allowed = False
            approval = MessageInterceptionApproval(
                id=uuid4(),
                binding_digest=bind,
                status="PENDING",
            )
            self._db.add(approval)
            self._db.flush()
            approval_id = approval.id

        result = self._persist_result(
            request=request,
            content=content,
            dest_digest=dest_digest,
            bind=bind,
            decision=verdict.decision,
            reason_code=verdict.reason_code,
            human_explanation=verdict.human_explanation,
            allowed=allowed,
            matched_rule_ids=list(verdict.matched_rule_ids),
            policy_snapshot=dict(verdict.policy_snapshot),
            approval_id=approval_id,
        )

        if approval_id is not None and result.receipt_id is not None:
            approval_row = (
                self._db.query(MessageInterceptionApproval)
                .filter(MessageInterceptionApproval.id == approval_id)
                .one()
            )
            approval_row.request_receipt_id = result.receipt_id
            self._db.flush()

        return result

    def _apply_guardrails(
        self, request: MessageInterceptionRequest, verdict: MessagePolicyVerdict
    ) -> MessagePolicyVerdict:
        """Enabled guardrails over a message the policy did not deny.

        The caller sends its own copy of the message, so MASK blocks here.
        """
        from rai_gateway.guardrails.configuration import GuardrailConfigurationService
        from rai_gateway.guardrails.engine import scan_value

        engine = GuardrailConfigurationService(self._db).engine(
            self._ai_system_id, can_mask=False
        )
        content = request.content
        if isinstance(content, bytes):
            content = content.decode("utf-8", errors="replace")
        scan_value(engine, content, request.direction)
        outcome = engine.outcome
        if not outcome.findings:
            return verdict
        snapshot = {**verdict.policy_snapshot, "guardrails": outcome.to_dict()}
        if not outcome.blocked:
            return replace(verdict, policy_snapshot=snapshot)
        return MessagePolicyVerdict(
            decision=MessageDecision.DENY.value,
            reason_code=MessageInterceptionReasonCode.POLICY_DENIED.value,
            human_explanation="Blocked by guardrail: "
            + ", ".join(outcome.blocking_names),
            matched_rule_ids=[f"guardrail:{k}" for k in outcome.template_keys],
            policy_snapshot=snapshot,
        )

    def _persist_result(
        self,
        *,
        request: MessageInterceptionRequest,
        content: Any,
        dest_digest: str,
        bind: str,
        decision: str,
        reason_code: str,
        human_explanation: str,
        allowed: bool,
        matched_rule_ids: list[str],
        policy_snapshot: dict[str, Any],
        approval_id: UUID | None,
    ) -> MessageInterceptionResult:
        receipt = MessageInterceptionReceipt(
            id=uuid4(),
            direction=request.direction,
            destination_kind=request.destination.kind,
            destination_id=request.destination.identifier,
            destination_digest=dest_digest,
            content_digest=content.content_digest,
            binding_digest=bind,
            decision=decision,
            reason_code=reason_code,
            human_explanation=human_explanation,
            matched_rule_ids=matched_rule_ids,
            policy_snapshot=policy_snapshot,
            approval_id=approval_id,
            correlation_id=request.correlation_id,
            actor_ref=request.actor_ref,
            stream_mode=request.stream_mode,
            content_byte_length=content.byte_length,
            content_capture_mode=content.capture_mode,
        )
        self._db.add(receipt)
        self._db.flush()
        return MessageInterceptionResult(
            allowed=allowed,
            decision=decision,
            reason_code=reason_code,
            human_explanation=human_explanation,
            receipt_id=receipt.id,
            binding_digest=bind,
            content_digest=content.content_digest,
            destination_digest=dest_digest,
            approval_id=approval_id,
            matched_rule_ids=matched_rule_ids,
        )
