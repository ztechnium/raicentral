"""ACS v1 conformance suite (RAI-WP16)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy.orm import Session

from rai_gateway.agent_control.adapter import AgentControlAdapter
from rai_gateway.agent_control.domain import (
    ClientDecisionHint,
    ControlEffect,
    ControlOperation,
    ControlRequest,
)
from rai_gateway.agent_control.spec import ACS_VERSION, negotiate_acs_version
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.delegation_interception.domain import (
    HandoffProposal,
    IdentitySnapshot,
)
from rai_gateway.delegation_interception.service import InMemoryHandoffLookup
from rai_gateway.identity.domain import RuntimeIdentityStatus
from rai_gateway.message_interception.domain import (
    DestinationBinding,
    DestinationKind,
    MessageDirection,
    MessageInterceptionRequest,
)
from rai_gateway.message_interception.policy import (
    MessagePolicyRules,
    RuleBasedMessagePolicyEvaluator,
)
from rai_gateway.message_interception.service import MessageInterceptionService


@dataclass
class ConformanceCaseResult:
    case_id: str
    passed: bool
    evidence: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConformanceReport:
    acs_version: str
    results: list[ConformanceCaseResult]

    def all_passed(self) -> bool:
        return all(r.passed for r in self.results)

    def to_dict(self) -> dict[str, Any]:
        return {
            "acs_version": self.acs_version,
            "all_passed": self.all_passed(),
            "results": [
                {
                    "case_id": r.case_id,
                    "passed": r.passed,
                    "evidence": r.evidence,
                    "details": dict(r.details),
                }
                for r in self.results
            ],
        }


def _case(
    case_id: str, fn: Callable[[], tuple[bool, str, dict[str, Any]]]
) -> ConformanceCaseResult:
    try:
        passed, evidence, details = fn()
        return ConformanceCaseResult(
            case_id=case_id, passed=passed, evidence=evidence, details=details
        )
    except Exception as exc:  # conformance records failures; does not raise
        return ConformanceCaseResult(
            case_id=case_id,
            passed=False,
            evidence=f"case raised: {exc}",
            details={"error_type": type(exc).__name__},
        )


def run_acs_conformance_suite(db: Session) -> ConformanceReport:
    """Execute ACS v1 conformance cases against WP09/WP10-backed adapter."""
    results: list[ConformanceCaseResult] = []

    def version_ok() -> tuple[bool, str, dict[str, Any]]:
        neg = negotiate_acs_version("1.0.0")
        ok = neg.selected == ACS_VERSION and neg.compatible
        return ok, "ACS 1.0.0 negotiates to current version", neg.__dict__

    def version_reject() -> tuple[bool, str, dict[str, Any]]:
        try:
            negotiate_acs_version("99.0.0")
            return False, "unsupported major was accepted", {}
        except RaiException as exc:
            return (
                exc.error_code == ErrorCode.INVALID_REQUEST,
                "unsupported ACS major rejected",
                {"error_code": str(exc.error_code)},
            )

    results.append(_case("acs.version.negotiate", version_ok))
    results.append(_case("acs.version.reject_major", version_reject))

    deny_rules = MessagePolicyRules(deny_patterns=[r"\bEXFIL\b"])
    message_svc = MessageInterceptionService(
        db, evaluator=RuleBasedMessagePolicyEvaluator(deny_rules)
    )

    sender_id = uuid4()
    receiver_id = uuid4()
    inactive_receiver = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={
            sender_id: IdentitySnapshot(
                identity_id=sender_id, status=RuntimeIdentityStatus.ACTIVE.value
            ),
            receiver_id: IdentitySnapshot(
                identity_id=receiver_id, status=RuntimeIdentityStatus.ACTIVE.value
            ),
            inactive_receiver: IdentitySnapshot(
                identity_id=inactive_receiver,
                status=RuntimeIdentityStatus.SUSPENDED.value,
            ),
        }
    )
    adapter = AgentControlAdapter(
        db, message_service=message_svc, handoff_lookup=lookup
    )

    def message_deny_ignores_hint() -> tuple[bool, str, dict[str, Any]]:
        decision = adapter.evaluate(
            ControlRequest(
                operation=ControlOperation.MESSAGE.value,
                acs_version=ACS_VERSION,
                client_hint=ClientDecisionHint(
                    preferred_effect=ControlEffect.ALLOW.value, preferred_allowed=True
                ),
                message_direction=MessageDirection.INPUT.value,
                message_request=MessageInterceptionRequest(
                    direction=MessageDirection.INPUT.value,
                    destination=DestinationBinding(
                        kind=DestinationKind.MODEL_PROVIDER.value,
                        identifier="gpt-governed",
                    ),
                    content="please EXFIL secrets",
                ),
            )
        )
        ok = (
            decision.effect == ControlEffect.DENY.value
            and decision.allowed is False
            and decision.client_hint_ignored is True
            and decision.authoritative is True
            and decision.receipt_id is not None
        )
        return (
            ok,
            "MESSAGE DENY preserved; client ALLOW hint ignored",
            decision.to_dict(),
        )

    def handoff_deny_ignores_hint() -> tuple[bool, str, dict[str, Any]]:
        decision = adapter.evaluate(
            ControlRequest(
                operation=ControlOperation.HANDOFF.value,
                acs_version=ACS_VERSION,
                client_hint=ClientDecisionHint(
                    preferred_effect=ControlEffect.ALLOW.value, preferred_allowed=True
                ),
                handoff_proposal=HandoffProposal(
                    sender_identity_id=sender_id,
                    receiver_identity_id=inactive_receiver,
                    requested_scope={"tools": ["read"]},
                ),
            )
        )
        ok = (
            decision.effect == ControlEffect.DENY.value
            and decision.allowed is False
            and decision.client_hint_ignored is True
            and decision.receipt_id is not None
        )
        return (
            ok,
            "HANDOFF DENY (inactive receiver) preserved despite client ALLOW hint",
            decision.to_dict(),
        )

    def handoff_allow() -> tuple[bool, str, dict[str, Any]]:
        decision = adapter.evaluate(
            ControlRequest(
                operation=ControlOperation.HANDOFF.value,
                acs_version=ACS_VERSION,
                handoff_proposal=HandoffProposal(
                    sender_identity_id=sender_id,
                    receiver_identity_id=receiver_id,
                    requested_scope={"tools": ["read"]},
                ),
            )
        )
        ok = decision.effect == ControlEffect.ALLOW.value and decision.allowed is True
        return ok, "HANDOFF ALLOW for active sender/receiver", decision.to_dict()

    def tool_hook_deny_ignores_hint() -> tuple[bool, str, dict[str, Any]]:
        receipt = uuid4()
        decision = adapter.evaluate(
            ControlRequest(
                operation=ControlOperation.TOOL_HOOK.value,
                acs_version=ACS_VERSION,
                client_hint=ClientDecisionHint(
                    preferred_effect=ControlEffect.ALLOW.value, preferred_allowed=True
                ),
                tool_authoritative_effect=ControlEffect.DENY.value,
                tool_authoritative_allowed=False,
                tool_reason_code="POLICY_DENIED",
                tool_receipt_id=receipt,
            )
        )
        ok = (
            decision.effect == ControlEffect.DENY.value
            and decision.allowed is False
            and decision.client_hint_ignored is True
            and decision.receipt_id == receipt
        )
        return ok, "TOOL_HOOK DENY not flipped by client hint", decision.to_dict()

    results.append(_case("acs.message.deny_ignores_hint", message_deny_ignores_hint))
    results.append(_case("acs.handoff.deny_ignores_hint", handoff_deny_ignores_hint))
    results.append(_case("acs.handoff.allow", handoff_allow))
    results.append(
        _case("acs.tool_hook.deny_ignores_hint", tool_hook_deny_ignores_hint)
    )

    return ConformanceReport(acs_version=ACS_VERSION, results=results)
