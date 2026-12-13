"""Shared ACS mapping and no-bypass enforcement for framework adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from rai_gateway.agent_control.domain import (
    ClientDecisionHint,
    ControlDecision,
    ControlEffect,
    ControlOperation,
    ControlRequest,
)
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.delegation_interception.domain import HandoffProposal
from rai_gateway.framework_integrations.bypass import BypassGuard
from rai_gateway.framework_integrations.domain import (
    FrameworkIntegrationDecision,
    FrameworkIntegrationReasonCode,
    NativeEventKind,
    NativeFrameworkEvent,
)
from rai_gateway.framework_integrations.protocol import ControlEvaluator
from rai_gateway.message_interception.domain import (
    DestinationBinding,
    DestinationKind,
    MessageDirection,
    MessageInterceptionRequest,
)


@dataclass
class ToolAuthorization:
    allowed: bool
    effect: str
    reason_code: str
    receipt_id: UUID | None = None


class ToolAuthorizer(ABC):
    """Server-side tool decision source for ACS TOOL_HOOK (enforcement or mock)."""

    @abstractmethod
    def authorize_tool(
        self,
        *,
        framework: str,
        event_name: str,
        tool_name: str,
        parameters: dict[str, Any],
        correlation_id: str,
        payload: dict[str, Any],
    ) -> ToolAuthorization: ...


class StaticToolAuthorizer(ToolAuthorizer):
    """Default tool authorizer: honors payload authoritative_* or denies unknown."""

    def __init__(
        self,
        *,
        default_effect: str = ControlEffect.DENY.value,
        allow_tools: frozenset[str] | None = None,
    ) -> None:
        self._default_effect = default_effect
        self._allow_tools = allow_tools

    def authorize_tool(
        self,
        *,
        framework: str,
        event_name: str,
        tool_name: str,
        parameters: dict[str, Any],
        correlation_id: str,
        payload: dict[str, Any],
    ) -> ToolAuthorization:
        if "authoritative_effect" in payload or "authoritative_allowed" in payload:
            effect = str(
                payload.get("authoritative_effect") or ControlEffect.DENY.value
            ).upper()
            allowed = payload.get("authoritative_allowed")
            if allowed is None:
                allowed = effect == ControlEffect.ALLOW.value
            receipt = payload.get("receipt_id")
            receipt_id = UUID(str(receipt)) if receipt else None
            if effect not in {
                ControlEffect.ALLOW.value,
                ControlEffect.DENY.value,
                ControlEffect.REQUIRE_APPROVAL.value,
            }:
                effect = ControlEffect.DENY.value
                allowed = False
            return ToolAuthorization(
                allowed=bool(allowed) and effect == ControlEffect.ALLOW.value,
                effect=effect,
                reason_code=str(
                    payload.get("reason_code")
                    or (
                        FrameworkIntegrationReasonCode.POLICY_ALLOWED.value
                        if allowed
                        else FrameworkIntegrationReasonCode.POLICY_DENIED.value
                    )
                ),
                receipt_id=receipt_id,
            )
        if self._allow_tools is not None and tool_name in self._allow_tools:
            return ToolAuthorization(
                allowed=True,
                effect=ControlEffect.ALLOW.value,
                reason_code=FrameworkIntegrationReasonCode.POLICY_ALLOWED.value,
                receipt_id=uuid4(),
            )
        effect = str(self._default_effect).upper()
        allowed = effect == ControlEffect.ALLOW.value
        return ToolAuthorization(
            allowed=allowed,
            effect=effect if allowed else ControlEffect.DENY.value,
            reason_code=(
                FrameworkIntegrationReasonCode.POLICY_ALLOWED.value
                if allowed
                else FrameworkIntegrationReasonCode.POLICY_DENIED.value
            ),
            receipt_id=uuid4() if allowed else None,
        )


class FrameworkIntegration(ABC):
    """Map framework-native events → ACS → native response; stamp BypassGuard."""

    framework_id: str
    supported_events: frozenset[str]

    def __init__(
        self,
        evaluator: ControlEvaluator,
        *,
        guard: BypassGuard | None = None,
        tool_authorizer: ToolAuthorizer | None = None,
    ) -> None:
        self._evaluator = evaluator
        self._guard = guard or BypassGuard()
        self._tool_authorizer = tool_authorizer or StaticToolAuthorizer()

    @property
    def guard(self) -> BypassGuard:
        return self._guard

    def authorize(self, event: NativeFrameworkEvent) -> FrameworkIntegrationDecision:
        if event.framework != self.framework_id:
            return self._fail_closed(
                event,
                reason_code=FrameworkIntegrationReasonCode.UNSUPPORTED_EVENT.value,
                explanation=(
                    f"Event framework {event.framework!r} does not match "
                    f"{self.framework_id!r}"
                ),
            )
        if event.event_name not in self.supported_events:
            return self._fail_closed(
                event,
                reason_code=FrameworkIntegrationReasonCode.UNSUPPORTED_EVENT.value,
                explanation=f"Unsupported event {event.event_name!r} for {self.framework_id}",
            )

        kind = str(event.kind or "").upper()
        try:
            if kind == NativeEventKind.MESSAGE.value:
                control = self._build_message_request(event)
            elif kind == NativeEventKind.HANDOFF.value:
                control = self._build_handoff_request(event)
            elif kind == NativeEventKind.TOOL.value:
                control = self._build_tool_request(event)
            else:
                return self._fail_closed(
                    event,
                    reason_code=FrameworkIntegrationReasonCode.UNSUPPORTED_EVENT.value,
                    explanation=f"Unsupported event kind {event.kind!r}",
                )
            decision = self._evaluator.evaluate(control)
        except RaiException as exc:
            return self._fail_closed(
                event,
                reason_code=str(
                    (exc.details or {}).get("reason_code")
                    or FrameworkIntegrationReasonCode.POLICY_DENIED.value
                ),
                explanation=str(exc),
                details={"error_code": str(exc.error_code)},
            )
        except Exception as exc:  # noqa: BLE001 — fail closed on unexpected mapping errors
            return self._fail_closed(
                event,
                reason_code=FrameworkIntegrationReasonCode.POLICY_DENIED.value,
                explanation=f"Framework integration evaluation failed closed: {exc}",
            )

        return self._finalize(event, decision)

    def assert_executable(
        self, correlation_id: str, *, action: str = "side_effect"
    ) -> None:
        self._guard.assert_executable(correlation_id, action=action)

    def _finalize(
        self, event: NativeFrameworkEvent, decision: ControlDecision
    ) -> FrameworkIntegrationDecision:
        allowed = bool(decision.allowed) and (
            str(decision.effect).upper() == ControlEffect.ALLOW.value
        )
        if allowed:
            self._guard.stamp_allow(event.correlation_id)
        else:
            self._guard.stamp_deny(event.correlation_id)

        reason = decision.reason_code
        if (
            not allowed
            and str(decision.effect).upper() == ControlEffect.REQUIRE_APPROVAL.value
        ):
            reason = reason or FrameworkIntegrationReasonCode.APPROVAL_REQUIRED.value
        elif not allowed:
            reason = reason or FrameworkIntegrationReasonCode.POLICY_DENIED.value
        else:
            reason = reason or FrameworkIntegrationReasonCode.POLICY_ALLOWED.value

        native = self.translate_decision(event, decision, executable=allowed)
        return FrameworkIntegrationDecision(
            allowed=allowed,
            effect=str(decision.effect).upper(),
            reason_code=str(reason),
            human_explanation=str(decision.human_explanation),
            framework=self.framework_id,
            kind=str(event.kind).upper(),
            event_name=event.event_name,
            correlation_id=event.correlation_id,
            acs_operation=str(decision.operation),
            acs_version=decision.acs_version,
            receipt_id=decision.receipt_id,
            client_hint_ignored=bool(decision.client_hint_ignored),
            authoritative=bool(decision.authoritative),
            executable=allowed,
            native_response=native,
            details=dict(decision.details or {}),
        )

    def _fail_closed(
        self,
        event: NativeFrameworkEvent,
        *,
        reason_code: str,
        explanation: str,
        details: dict[str, Any] | None = None,
    ) -> FrameworkIntegrationDecision:
        self._guard.stamp_deny(event.correlation_id)
        synthetic = ControlDecision(
            allowed=False,
            effect=ControlEffect.DENY.value,
            reason_code=reason_code,
            human_explanation=explanation,
            acs_version="",
            operation=str(event.kind or "").upper() or "UNKNOWN",
            client_hint_ignored=False,
            authoritative=True,
            details=dict(details or {}),
        )
        native = self.translate_decision(event, synthetic, executable=False)
        return FrameworkIntegrationDecision(
            allowed=False,
            effect=ControlEffect.DENY.value,
            reason_code=reason_code,
            human_explanation=explanation,
            framework=self.framework_id,
            kind=str(event.kind or "").upper(),
            event_name=event.event_name,
            correlation_id=event.correlation_id,
            acs_operation=synthetic.operation,
            acs_version=None,
            receipt_id=None,
            client_hint_ignored=False,
            authoritative=True,
            executable=False,
            native_response=native,
            details=dict(details or {}),
        )

    def _client_hint(self, event: NativeFrameworkEvent) -> ClientDecisionHint | None:
        if (
            event.client_preferred_effect is None
            and event.client_preferred_allowed is None
        ):
            return None
        return ClientDecisionHint(
            preferred_effect=event.client_preferred_effect,
            preferred_allowed=event.client_preferred_allowed,
        )

    def _build_message_request(self, event: NativeFrameworkEvent) -> ControlRequest:
        payload = event.payload or {}
        direction = str(
            payload.get("direction") or MessageDirection.INPUT.value
        ).upper()
        dest_kind = str(
            payload.get("destination_kind") or DestinationKind.MODEL_PROVIDER.value
        )
        dest_id = str(
            payload.get("destination_id")
            or payload.get("model")
            or payload.get("agent")
            or "framework-model"
        )
        content = payload.get("content")
        if content is None:
            content = payload.get("message") or payload.get("text") or ""
        message_request = MessageInterceptionRequest(
            direction=direction,
            destination=DestinationBinding(kind=dest_kind, identifier=dest_id),
            content=content,
            correlation_id=event.correlation_id,
            actor_ref=str(payload.get("actor_ref") or self.framework_id),
            policy_context={
                "framework": self.framework_id,
                "event_name": event.event_name,
                **dict(payload.get("policy_context") or {}),
            },
        )
        return ControlRequest(
            operation=ControlOperation.MESSAGE.value,
            correlation_id=event.correlation_id,
            client_hint=self._client_hint(event),
            message_direction=direction,
            message_request=message_request,
            attributes={"framework": self.framework_id, "event_name": event.event_name},
        )

    def _build_handoff_request(self, event: NativeFrameworkEvent) -> ControlRequest:
        payload = event.payload or {}
        sender = _as_uuid(
            payload.get("sender_identity_id") or payload.get("from_identity_id"),
            field_name="sender_identity_id",
        )
        receiver = _as_uuid(
            payload.get("receiver_identity_id") or payload.get("to_identity_id"),
            field_name="receiver_identity_id",
        )
        scope = payload.get("requested_scope") or payload.get("scope") or {}
        if not isinstance(scope, dict):
            scope = {"raw": scope}
        parent = payload.get("parent_delegation_id")
        parent_id = (
            _as_uuid(parent, field_name="parent_delegation_id") if parent else None
        )
        proposal = HandoffProposal(
            sender_identity_id=sender,
            receiver_identity_id=receiver,
            requested_scope=scope,
            parent_delegation_id=parent_id,
            correlation_id=event.correlation_id,
            handoff_payload=payload.get("handoff_payload") or payload.get("context"),
            attributes={
                "framework": self.framework_id,
                "event_name": event.event_name,
                **dict(payload.get("attributes") or {}),
            },
        )
        return ControlRequest(
            operation=ControlOperation.HANDOFF.value,
            correlation_id=event.correlation_id,
            client_hint=self._client_hint(event),
            handoff_proposal=proposal,
            attributes={"framework": self.framework_id, "event_name": event.event_name},
        )

    def _build_tool_request(self, event: NativeFrameworkEvent) -> ControlRequest:
        payload = event.payload or {}
        tool_name = str(
            payload.get("tool")
            or payload.get("tool_name")
            or payload.get("name")
            or "unknown_tool"
        )
        parameters = payload.get("parameters") or payload.get("arguments") or {}
        if not isinstance(parameters, dict):
            parameters = {"raw": parameters}
        auth = self._tool_authorizer.authorize_tool(
            framework=self.framework_id,
            event_name=event.event_name,
            tool_name=tool_name,
            parameters=parameters,
            correlation_id=event.correlation_id,
            payload=payload,
        )
        return ControlRequest(
            operation=ControlOperation.TOOL_HOOK.value,
            correlation_id=event.correlation_id,
            client_hint=self._client_hint(event),
            tool_authoritative_effect=auth.effect,
            tool_authoritative_allowed=auth.allowed,
            tool_reason_code=auth.reason_code,
            tool_receipt_id=auth.receipt_id,
            attributes={
                "framework": self.framework_id,
                "event_name": event.event_name,
                "tool_name": tool_name,
                "parameter_keys": sorted(parameters.keys()),
            },
        )

    @abstractmethod
    def translate_decision(
        self,
        event: NativeFrameworkEvent,
        decision: ControlDecision,
        *,
        executable: bool,
    ) -> dict[str, Any]:
        """Framework-native response shape (allow/deny/block semantics)."""


def _as_uuid(value: Any, *, field_name: str) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message=f"Invalid UUID for {field_name}",
            details={"field": field_name, "value": str(value)},
        ) from exc
