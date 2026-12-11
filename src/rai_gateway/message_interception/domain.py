"""Domain types for RAI-WP09 message interception."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID


class MessageDirection(StrEnum):
    """INPUT is pre-dispatch; OUTPUT is pre-release to a sink/caller."""

    INPUT = "INPUT"
    OUTPUT = "OUTPUT"


class MessageDecision(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"


class DestinationKind(StrEnum):
    MODEL_PROVIDER = "MODEL_PROVIDER"
    TOOL = "TOOL"
    MCP = "MCP"
    AGENT = "AGENT"
    CALLER = "CALLER"
    EXTERNAL_URL = "EXTERNAL_URL"
    OTHER = "OTHER"


class ContentCaptureMode(StrEnum):
    HASH_ONLY = "HASH_ONLY"
    METADATA_ONLY = "METADATA_ONLY"
    REDACTED = "REDACTED"
    DO_NOT_STORE = "DO_NOT_STORE"


class StreamMode(StrEnum):
    BUFFERED = "BUFFERED"
    INCREMENTAL = "INCREMENTAL"


class MessageInterceptionReasonCode(StrEnum):
    POLICY_ALLOWED = "POLICY_ALLOWED"
    POLICY_DENIED = "POLICY_DENIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVAL_GRANTED = "APPROVAL_GRANTED"
    APPROVAL_BINDING_MISMATCH = "APPROVAL_BINDING_MISMATCH"
    APPROVAL_NOT_FOUND = "APPROVAL_NOT_FOUND"
    APPROVAL_REJECTED = "APPROVAL_REJECTED"
    APPROVAL_PENDING = "APPROVAL_PENDING"
    DESTINATION_NOT_ALLOWED = "DESTINATION_NOT_ALLOWED"
    POLICY_EVALUATION_FAILED = "POLICY_EVALUATION_FAILED"
    STREAM_UNEVALUATED_TAIL = "STREAM_UNEVALUATED_TAIL"
    STREAM_DENIED = "STREAM_DENIED"


POLICY_EFFECT_PRECEDENCE = "DENY > REQUIRE_APPROVAL > ALLOW"


@dataclass(frozen=True)
class DestinationBinding:
    kind: str
    identifier: str
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ContentBinding:
    content_digest: str
    byte_length: int
    capture_mode: str = ContentCaptureMode.HASH_ONLY.value
    media_type: str | None = None


@dataclass
class MessageInterceptionRequest:
    direction: str
    destination: DestinationBinding
    content: str | bytes | dict[str, Any]
    correlation_id: str | None = None
    actor_ref: str | None = None
    approval_id: UUID | None = None
    media_type: str | None = None
    stream_mode: str | None = None
    policy_context: dict[str, Any] = field(default_factory=dict)


@dataclass
class MessagePolicyVerdict:
    decision: str
    reason_code: str
    human_explanation: str
    matched_rule_ids: list[str] = field(default_factory=list)
    policy_snapshot: dict[str, Any] = field(default_factory=dict)


@dataclass
class MessageInterceptionResult:
    allowed: bool
    decision: str
    reason_code: str
    human_explanation: str
    receipt_id: UUID | None
    binding_digest: str
    content_digest: str
    destination_digest: str
    approval_id: UUID | None = None
    matched_rule_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "decision": self.decision,
            "reason_code": self.reason_code,
            "human_explanation": self.human_explanation,
            "receipt_id": str(self.receipt_id) if self.receipt_id else None,
            "binding_digest": self.binding_digest,
            "content_digest": self.content_digest,
            "destination_digest": self.destination_digest,
            "approval_id": str(self.approval_id) if self.approval_id else None,
            "matched_rule_ids": list(self.matched_rule_ids),
        }
