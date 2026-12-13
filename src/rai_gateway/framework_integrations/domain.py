"""Domain types for native framework integrations (RAI-WP26)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID


class FrameworkId(StrEnum):
    OPENAI_AGENTS = "openai_agents"
    LANGGRAPH = "langgraph"
    GOOGLE_ADK = "google_adk"
    CREWAI = "crewai"
    MICROSOFT_AGENT = "microsoft_agent"


class NativeEventKind(StrEnum):
    MESSAGE = "MESSAGE"
    TOOL = "TOOL"
    HANDOFF = "HANDOFF"


class FrameworkIntegrationReasonCode(StrEnum):
    POLICY_ALLOWED = "POLICY_ALLOWED"
    POLICY_DENIED = "POLICY_DENIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    UNSUPPORTED_EVENT = "UNSUPPORTED_EVENT"
    BYPASS_ATTEMPT = "BYPASS_ATTEMPT"
    EVALUATOR_MISSING = "EVALUATOR_MISSING"
    UNKNOWN_EFFECT_FAIL_CLOSED = "UNKNOWN_EFFECT_FAIL_CLOSED"


@dataclass(frozen=True)
class NativeFrameworkEvent:
    """Framework-native event envelope (dict payload, no hard framework deps)."""

    framework: str
    kind: str
    event_name: str
    correlation_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    client_preferred_effect: str | None = None
    client_preferred_allowed: bool | None = None


@dataclass
class FrameworkIntegrationDecision:
    allowed: bool
    effect: str
    reason_code: str
    human_explanation: str
    framework: str
    kind: str
    event_name: str
    correlation_id: str
    acs_operation: str
    acs_version: str | None = None
    receipt_id: UUID | None = None
    client_hint_ignored: bool = False
    authoritative: bool = True
    executable: bool = False
    native_response: dict[str, Any] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "effect": self.effect,
            "reason_code": self.reason_code,
            "human_explanation": self.human_explanation,
            "framework": self.framework,
            "kind": self.kind,
            "event_name": self.event_name,
            "correlation_id": self.correlation_id,
            "acs_operation": self.acs_operation,
            "acs_version": self.acs_version,
            "receipt_id": str(self.receipt_id) if self.receipt_id else None,
            "client_hint_ignored": self.client_hint_ignored,
            "authoritative": self.authoritative,
            "executable": self.executable,
            "native_response": dict(self.native_response),
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class FrameworkCapability:
    framework: str
    display_name: str
    supported_events: frozenset[str]
    acs_operations: frozenset[str]
    docs_anchor: str
