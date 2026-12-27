"""Server side of agent control for one authenticated agent.

The agent's identity, its delegations and every tool decision come from the
database and the runtime gateway. Nothing the agent sends about its own
authority is used.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.agent_control.adapter import AgentControlAdapter
from rai_gateway.client_hooks.resource_mapping import HookResourceMapper
from rai_gateway.core.config import settings
from rai_gateway.delegation_interception.database_lookup import DatabaseHandoffLookup
from rai_gateway.delegation_interception.domain import (
    HandoffAuthorizationResult,
    HandoffProposal,
    HandoffReasonCode,
)
from rai_gateway.delegation_interception.service import DelegationInterceptionService
from rai_gateway.framework_integrations.base import ToolAuthorization, ToolAuthorizer
from rai_gateway.framework_integrations.domain import (
    FrameworkIntegrationDecision,
    NativeFrameworkEvent,
)
from rai_gateway.framework_integrations.registry import create_framework_integration
from rai_gateway.identity.domain import DelegatorType
from rai_gateway.identity.errors import IdentityError
from rai_gateway.identity.resolver import RuntimeAuthorityContext
from rai_gateway.identity.service import DelegationService
from rai_gateway.message_interception.domain import (
    DestinationBinding,
    DestinationKind,
    MessageDirection,
    MessageInterceptionRequest,
    MessageInterceptionResult,
)
from rai_gateway.message_interception.policy import (
    MessagePolicyRules,
    RuleBasedMessagePolicyEvaluator,
)
from rai_gateway.message_interception.service import MessageInterceptionService
from rai_gateway.runtime_enforcement.domain import (
    ExecutionSource,
)
from rai_gateway.runtime_enforcement.gateway import RuntimeGateway
from rai_gateway.runtime_enforcement.gateway_action import (
    GatewayAction,
    GatewayActionType,
    GatewayEnforcementMode,
)

_AUTHORITY_KEYS = frozenset(
    {
        "actor_ref",
        "authoritative_allowed",
        "authoritative_effect",
        "from_identity_id",
        "policy_context",
        "reason_code",
        "receipt_id",
        "sender_identity_id",
    }
)

_SCOPE_KEYS = frozenset(
    {
        "scope_version",
        "models",
        "data_sources",
        "mcp_servers",
        "tools",
        "environments",
        "model_ids",
        "data_source_ids",
        "mcp_server_ids",
        "tool_ids",
        "environment",
    }
)


def configured_message_rules() -> MessagePolicyRules:
    destinations = settings.agent_message_allowed_destinations
    return MessagePolicyRules(
        deny_patterns=list(settings.agent_message_deny_patterns),
        approval_patterns=list(settings.agent_message_approval_patterns),
        allowed_destinations=None if destinations is None else set(destinations),
    )


class GatewayToolAuthorizer(ToolAuthorizer):
    """Tool decisions from the runtime gateway, with a receipt."""

    def __init__(
        self, db: Session, *, credential_secret: str, runtime_identity_id: UUID
    ) -> None:
        self._db = db
        self._secret = credential_secret
        self._identity_id = runtime_identity_id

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
        mapped = HookResourceMapper(self._db).resolve_mcp_tool(
            runtime_identity_id=self._identity_id,
            native_mcp_name=payload.get("mcp_server"),
            native_tool_name=tool_name,
            parameters=parameters,
        )
        if mapped.error_code:
            return ToolAuthorization(False, "DENY", mapped.error_code)
        is_mcp = mapped.integration_id is not None
        decision = RuntimeGateway(
            self._db, mode=GatewayEnforcementMode.ENFORCE
        ).authorize_gateway_action(
            GatewayAction(
                action_type=GatewayActionType.MCP_TOOL_CALL.value
                if is_mcp
                else GatewayActionType.TOOL_CALL.value,
                execution_source=ExecutionSource.SDK_HOOK.value,
                integration_type="mcp" if is_mcp else "tool",
                integration_id=mapped.integration_id,
                tool_id=mapped.tool_id,
                parameters=parameters,
                delegation_id=_optional_uuid(payload.get("delegation_id")),
                approval_request_id=_optional_uuid(payload.get("approval_request_id")),
                correlation_id=correlation_id,
                client_context={"framework": framework, "event_name": event_name},
            ),
            credential_secret=self._secret,
        )
        effect = decision.decision
        if effect == "MONITOR":
            effect = "ALLOW"
        return ToolAuthorization(
            allowed=decision.allowed,
            effect=effect,
            reason_code=(decision.reason_codes or ["POLICY_ALLOWED"])[0],
            receipt_id=decision.receipt_id,
        )


class AgentControlRuntime:
    def __init__(
        self,
        db: Session,
        *,
        authority: RuntimeAuthorityContext,
        credential_secret: str,
    ) -> None:
        self._db = db
        self._secret = credential_secret
        self.identity_id: UUID = authority.runtime_identity.id
        self._messages = MessageInterceptionService(
            db,
            evaluator=RuleBasedMessagePolicyEvaluator(configured_message_rules()),
            ai_system_id=authority.ai_system.id,
        )
        self._handoffs = DelegationInterceptionService(
            db, lookup=DatabaseHandoffLookup(db)
        )

    @property
    def _actor(self) -> str:
        return f"runtime_identity:{self.identity_id}"

    def authorize_message(
        self,
        *,
        direction: str,
        destination: DestinationBinding,
        content: str | dict[str, Any],
        approval_id: UUID | None = None,
        correlation_id: str | None = None,
    ) -> MessageInterceptionResult:
        request = MessageInterceptionRequest(
            direction=direction,
            destination=destination,
            content=content,
            approval_id=approval_id,
            correlation_id=correlation_id,
            actor_ref=self._actor,
        )
        if direction == MessageDirection.OUTPUT.value:
            result = self._messages.intercept_output(request)
        else:
            result = self._messages.intercept_input(request)
        self._db.commit()
        return result

    def authorize_handoff(
        self,
        *,
        receiver_identity_id: UUID,
        requested_scope: dict[str, Any],
        parent_delegation_id: UUID | None = None,
        payload: str | dict[str, Any] | None = None,
        expires_in_seconds: int = 3600,
        correlation_id: str | None = None,
    ) -> HandoffAuthorizationResult:
        """Decide a handoff and, when allowed, create the delegation it needs.

        The receipt and the delegation are committed together.
        """
        proposal = HandoffProposal(
            sender_identity_id=self.identity_id,
            receiver_identity_id=receiver_identity_id,
            requested_scope=requested_scope,
            parent_delegation_id=parent_delegation_id,
            correlation_id=correlation_id,
        )
        unknown = sorted(set(requested_scope) - _SCOPE_KEYS)
        if unknown:
            # A misspelled key would otherwise read as "everything".
            denied = self._handoffs.deny(
                proposal,
                reason_code=HandoffReasonCode.INVALID_SCOPE,
                human_explanation=f"Unknown scope fields: {', '.join(unknown)}",
            )
            self._db.commit()
            return denied
        if payload is not None:
            message = self.authorize_message(
                direction=MessageDirection.INPUT.value,
                destination=DestinationBinding(
                    kind=DestinationKind.AGENT.value,
                    identifier=str(receiver_identity_id),
                ),
                content=payload,
                correlation_id=correlation_id,
            )
            if not message.allowed:
                denied = self._handoffs.deny(
                    proposal,
                    reason_code=HandoffReasonCode.PAYLOAD_DENIED,
                    human_explanation=message.human_explanation,
                )
                self._db.commit()
                return denied
        result = self._handoffs.authorize_handoff(proposal)
        if not result.allowed:
            self._db.commit()
            return result
        try:
            grant = DelegationService(self._db).create_delegation(
                delegator_type=DelegatorType.RUNTIME_IDENTITY.value,
                delegator_id=str(self.identity_id),
                delegate_runtime_identity_id=receiver_identity_id,
                scope=result.effective_scope or {},
                created_by=self._actor,
                parent_delegation_id=parent_delegation_id,
                expires_at=datetime.now(timezone.utc)
                + timedelta(seconds=expires_in_seconds),
            )
        except IdentityError as exc:
            self._db.rollback()
            denied = self._handoffs.deny(
                proposal,
                reason_code=HandoffReasonCode.DELEGATION_REFUSED,
                human_explanation=str(exc),
            )
            self._db.commit()
            return denied
        result.delegation_id = grant.id
        return result

    def authorize_framework_event(
        self, event: NativeFrameworkEvent, *, expires_in_seconds: int = 3600
    ) -> FrameworkIntegrationDecision:
        """Raises ``KeyError`` for an unknown framework."""
        payload = {k: v for k, v in event.payload.items() if k not in _AUTHORITY_KEYS}
        payload["actor_ref"] = self._actor
        payload["sender_identity_id"] = str(self.identity_id)
        clean = NativeFrameworkEvent(
            framework=event.framework,
            kind=event.kind,
            event_name=event.event_name,
            correlation_id=event.correlation_id,
            payload=payload,
            client_preferred_effect=event.client_preferred_effect,
            client_preferred_allowed=event.client_preferred_allowed,
        )
        adapter = AgentControlAdapter(
            self._db,
            message_service=self._messages,
            handoff_service=_GrantingHandoffs(self, expires_in_seconds),
        )
        integration = create_framework_integration(
            event.framework,
            adapter,
            tool_authorizer=GatewayToolAuthorizer(
                self._db,
                credential_secret=self._secret,
                runtime_identity_id=self.identity_id,
            ),
        )
        decision = integration.authorize(clean)
        self._db.commit()
        return decision


class _GrantingHandoffs(DelegationInterceptionService):
    """Lets framework handoffs take the same path as ``authorize_handoff``."""

    def __init__(self, runtime: AgentControlRuntime, expires_in_seconds: int) -> None:
        self._runtime = runtime
        self._expires_in_seconds = expires_in_seconds

    def authorize_handoff(
        self, proposal: HandoffProposal
    ) -> HandoffAuthorizationResult:
        return self._runtime.authorize_handoff(
            receiver_identity_id=proposal.receiver_identity_id,
            requested_scope=proposal.requested_scope,
            parent_delegation_id=proposal.parent_delegation_id,
            payload=proposal.handoff_payload,
            expires_in_seconds=self._expires_in_seconds,
            correlation_id=proposal.correlation_id,
        )


def _optional_uuid(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None


__all__ = [
    "AgentControlRuntime",
    "GatewayToolAuthorizer",
    "configured_message_rules",
]
