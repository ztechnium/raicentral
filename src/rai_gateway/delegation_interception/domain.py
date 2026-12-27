"""Domain types for RAI-WP10 agent-to-agent delegation interception."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


class HandoffDecision:
    ALLOW = "ALLOW"
    DENY = "DENY"


class HandoffReasonCode:
    HANDOFF_AUTHORIZED = "HANDOFF_AUTHORIZED"
    SENDER_IDENTITY_INACTIVE = "SENDER_IDENTITY_INACTIVE"
    SENDER_IDENTITY_NOT_FOUND = "SENDER_IDENTITY_NOT_FOUND"
    RECEIVER_IDENTITY_INACTIVE = "RECEIVER_IDENTITY_INACTIVE"
    RECEIVER_IDENTITY_NOT_FOUND = "RECEIVER_IDENTITY_NOT_FOUND"
    PARENT_REVOKED = "PARENT_REVOKED"
    PARENT_INACTIVE = "PARENT_INACTIVE"
    PARENT_NOT_FOUND = "PARENT_NOT_FOUND"
    SCOPE_EXCEEDS_PARENT = "SCOPE_EXCEEDS_PARENT"
    SCOPE_EXCEEDS_SENDER = "SCOPE_EXCEEDS_SENDER"
    DEPTH_EXCEEDED = "DEPTH_EXCEEDED"
    CYCLE_DETECTED = "CYCLE_DETECTED"
    SENDER_NOT_PARENT_DELEGATE = "SENDER_NOT_PARENT_DELEGATE"
    PAYLOAD_DENIED = "PAYLOAD_DENIED"
    INVALID_SCOPE = "INVALID_SCOPE"
    DELEGATION_REFUSED = "DELEGATION_REFUSED"
    EVALUATION_FAILED = "EVALUATION_FAILED"


@dataclass(frozen=True)
class IdentitySnapshot:
    identity_id: UUID
    status: str
    agent_id: UUID | None = None


@dataclass(frozen=True)
class ParentDelegationSnapshot:
    delegation_id: UUID
    status: str
    delegate_runtime_identity_id: UUID
    scope: dict[str, Any]
    chain_identity_ids: tuple[UUID, ...] = ()
    chain_depth: int = 1


@dataclass
class HandoffProposal:
    sender_identity_id: UUID
    receiver_identity_id: UUID
    requested_scope: dict[str, Any]
    parent_delegation_id: UUID | None = None
    correlation_id: str | None = None
    handoff_payload: str | dict[str, Any] | None = None
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class HandoffAuthorizationResult:
    allowed: bool
    decision: str
    reason_code: str
    human_explanation: str
    receipt_id: UUID | None
    effective_scope: dict[str, Any] | None = None
    chain_depth: int | None = None
    # Set when the caller created the delegation this decision allows.
    delegation_id: UUID | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "decision": self.decision,
            "reason_code": self.reason_code,
            "human_explanation": self.human_explanation,
            "receipt_id": str(self.receipt_id) if self.receipt_id else None,
            "effective_scope": self.effective_scope,
            "chain_depth": self.chain_depth,
            "delegation_id": str(self.delegation_id) if self.delegation_id else None,
        }
