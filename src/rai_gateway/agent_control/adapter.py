"""Versioned Agent Control adapter over WP09/WP10 gates (RAI-WP16)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from rai_gateway.agent_control.authority import finalize_authoritative_decision
from rai_gateway.agent_control.domain import (
    ControlDecision,
    ControlEffect,
    ControlOperation,
    ControlRequest,
)
from rai_gateway.agent_control.spec import ACS_VERSION, negotiate_acs_version
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.delegation_interception.service import (
    DelegationInterceptionService,
    HandoffLookup,
)
from rai_gateway.message_interception.domain import MessageDirection
from rai_gateway.message_interception.service import MessageInterceptionService


class AgentControlAdapter:
    """ACS v1 adapter: versioned control entry that preserves server authority."""

    VERSION = ACS_VERSION

    def __init__(
        self,
        db: Session,
        *,
        message_service: MessageInterceptionService | None = None,
        handoff_service: DelegationInterceptionService | None = None,
        handoff_lookup: HandoffLookup | None = None,
    ) -> None:
        self._db = db
        self._message = message_service or MessageInterceptionService(db)
        if handoff_service is not None:
            self._handoff = handoff_service
        elif handoff_lookup is not None:
            self._handoff = DelegationInterceptionService(db, lookup=handoff_lookup)
        else:
            self._handoff = None

    def evaluate(self, request: ControlRequest) -> ControlDecision:
        negotiation = negotiate_acs_version(request.acs_version)
        operation = str(request.operation or "").upper()
        if operation == ControlOperation.MESSAGE.value:
            return self._evaluate_message(request, acs_version=negotiation.selected)
        if operation == ControlOperation.HANDOFF.value:
            return self._evaluate_handoff(request, acs_version=negotiation.selected)
        if operation == ControlOperation.TOOL_HOOK.value:
            return self._evaluate_tool_hook(request, acs_version=negotiation.selected)
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message="Unsupported ACS operation",
            details={"operation": request.operation},
        )

    def _evaluate_message(
        self, request: ControlRequest, *, acs_version: str
    ) -> ControlDecision:
        if request.message_request is None:
            raise RaiException(
                error_code=ErrorCode.INVALID_REQUEST,
                message="MESSAGE operation requires message_request",
            )
        direction = (request.message_direction or MessageDirection.INPUT.value).upper()
        if direction == MessageDirection.OUTPUT.value:
            result = self._message.intercept_output(request.message_request)
        else:
            result = self._message.intercept_input(request.message_request)

        allowed = bool(result.allowed)
        effect = str(result.decision)
        return finalize_authoritative_decision(
            allowed=allowed,
            effect=effect,
            reason_code=str(result.reason_code),
            human_explanation=str(result.human_explanation),
            acs_version=acs_version,
            operation=ControlOperation.MESSAGE.value,
            receipt_id=result.receipt_id,
            client_hint=request.client_hint,
            details={"direction": direction},
        )

    def _evaluate_handoff(
        self, request: ControlRequest, *, acs_version: str
    ) -> ControlDecision:
        if self._handoff is None:
            raise RaiException(
                error_code=ErrorCode.INVALID_REQUEST,
                message="HANDOFF operation requires handoff lookup/service",
            )
        if request.handoff_proposal is None:
            raise RaiException(
                error_code=ErrorCode.INVALID_REQUEST,
                message="HANDOFF operation requires handoff_proposal",
            )
        result = self._handoff.authorize_handoff(request.handoff_proposal)
        return finalize_authoritative_decision(
            allowed=bool(result.allowed),
            effect=str(result.decision),
            reason_code=str(result.reason_code),
            human_explanation=str(result.human_explanation),
            acs_version=acs_version,
            operation=ControlOperation.HANDOFF.value,
            receipt_id=result.receipt_id,
            client_hint=request.client_hint,
            details={
                "effective_scope": result.effective_scope,
                "chain_depth": result.chain_depth,
                "delegation_id": str(result.delegation_id)
                if result.delegation_id
                else None,
            },
        )

    def _evaluate_tool_hook(
        self, request: ControlRequest, *, acs_version: str
    ) -> ControlDecision:
        """Wrap a precomputed authoritative tool decision (enforcement/mock).

        ACS does not re-run policy here; it guarantees the client cannot flip the
        effect. Callers pass the server decision via tool_authoritative_*.
        """
        effect = (request.tool_authoritative_effect or ControlEffect.DENY.value).upper()
        if request.tool_authoritative_allowed is None:
            allowed = effect == ControlEffect.ALLOW.value
        else:
            allowed = bool(request.tool_authoritative_allowed)
        reason = request.tool_reason_code or (
            "TOOL_HOOK_ALLOWED" if allowed else "TOOL_HOOK_DENIED"
        )
        explanation = (
            "Tool hook authorized by authoritative enforcement"
            if allowed
            else "Tool hook denied by authoritative enforcement"
        )
        return finalize_authoritative_decision(
            allowed=allowed,
            effect=effect,
            reason_code=reason,
            human_explanation=explanation,
            acs_version=acs_version,
            operation=ControlOperation.TOOL_HOOK.value,
            receipt_id=request.tool_receipt_id,
            client_hint=request.client_hint,
            details=dict(request.attributes or {}),
        )
