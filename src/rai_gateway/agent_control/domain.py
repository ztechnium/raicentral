"""Domain types for the Agent Control Specification adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID


class ControlOperation(StrEnum):
    MESSAGE = "MESSAGE"
    HANDOFF = "HANDOFF"
    TOOL_HOOK = "TOOL_HOOK"


class ControlEffect(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"


@dataclass(frozen=True)
class ClientDecisionHint:
    """Optional client-supplied preference — never authoritative."""

    preferred_effect: str | None = None
    preferred_allowed: bool | None = None
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class ControlRequest:
    operation: str
    acs_version: str | None = None
    correlation_id: str | None = None
    client_hint: ClientDecisionHint | None = None
    # MESSAGE
    message_request: Any | None = None
    message_direction: str | None = None  # INPUT | OUTPUT
    # HANDOFF
    handoff_proposal: Any | None = None
    # TOOL_HOOK — precomputed authoritative effect from enforcement (or mock)
    tool_authoritative_effect: str | None = None
    tool_authoritative_allowed: bool | None = None
    tool_reason_code: str | None = None
    tool_receipt_id: UUID | None = None
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class ControlDecision:
    allowed: bool
    effect: str
    reason_code: str
    human_explanation: str
    acs_version: str
    operation: str
    receipt_id: UUID | None = None
    client_hint_ignored: bool = False
    authoritative: bool = True
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "effect": self.effect,
            "reason_code": self.reason_code,
            "human_explanation": self.human_explanation,
            "acs_version": self.acs_version,
            "operation": self.operation,
            "receipt_id": str(self.receipt_id) if self.receipt_id else None,
            "client_hint_ignored": self.client_hint_ignored,
            "authoritative": self.authoritative,
            "details": dict(self.details),
        }
