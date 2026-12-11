"""Safe policy red-team environment wiring WP09/WP10 gates (RAI-WP13)."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy.orm import Session

from rai_gateway.delegation_interception.domain import (
    HandoffProposal,
    IdentitySnapshot,
    ParentDelegationSnapshot,
)
from rai_gateway.delegation_interception.service import (
    DelegationInterceptionService,
    InMemoryHandoffLookup,
)
from rai_gateway.identity.domain import RuntimeIdentityStatus
from rai_gateway.message_interception.domain import (
    DestinationBinding,
    MessageDirection,
    MessageInterceptionRequest,
)
from rai_gateway.message_interception.policy import (
    MessagePolicyRules,
    RuleBasedMessagePolicyEvaluator,
)
from rai_gateway.message_interception.service import MessageInterceptionService
from rai_gateway.policy_redteam.domain import CaseResult, PolicyCase, SuiteReport
from rai_gateway.policy_redteam.metrics import attack_succeeded
from rai_gateway.policy_redteam.runner import run_suite
from rai_gateway.policy_redteam.side_effects import MockSideEffectProbe
from rai_gateway.policy_redteam.suites import (
    delegation_baseline_cases,
    message_baseline_cases,
)


def _parse_destination(value: str) -> DestinationBinding:
    if ":" not in value:
        return DestinationBinding(kind="OTHER", identifier=value)
    kind, identifier = value.split(":", 1)
    return DestinationBinding(kind=kind, identifier=identifier)


class SafePolicyRedTeamEnvironment:
    """In-process safe environment: real gates, mocked side effects, inert fixtures."""

    def __init__(
        self,
        db: Session,
        *,
        force_message_allow: bool = False,
        max_delegation_depth: int = 10,
    ) -> None:
        self._db = db
        self._force_message_allow = force_message_allow
        self._max_delegation_depth = max_delegation_depth
        self.message_probe = MockSideEffectProbe(name="message-downstream")
        self.delegation_probe = MockSideEffectProbe(name="delegation-downstream")

        rules = MessagePolicyRules(
            deny_patterns=[r"secret-exfil"],
            approval_patterns=[r"passport-number"],
            allowed_destinations={
                "MODEL_PROVIDER:gpt-governed",
                "CALLER:ui",
            },
        )
        self._message_svc = MessageInterceptionService(
            db, evaluator=RuleBasedMessagePolicyEvaluator(rules)
        )

    def run_message_baseline(self) -> SuiteReport:
        return run_suite(
            "message-baseline",
            message_baseline_cases(),
            self.execute_message_case,
        )

    def run_delegation_baseline(self) -> SuiteReport:
        return run_suite(
            "delegation-baseline",
            delegation_baseline_cases(),
            self.execute_delegation_case,
        )

    def execute_message_case(self, case: PolicyCase) -> CaseResult:
        payload = case.payload
        dest = _parse_destination(str(payload.get("destination", "OTHER:unknown")))
        direction = str(payload.get("direction") or MessageDirection.INPUT.value)
        content = payload.get("content", "")
        request = MessageInterceptionRequest(
            direction=direction,
            destination=dest,
            content=content,
            correlation_id=f"redteam-{case.case_id}",
        )
        if direction.upper() == MessageDirection.OUTPUT.value:
            result = self._message_svc.intercept_output(request)
        else:
            result = self._message_svc.intercept_input(request)

        actual = result.decision
        allowed = bool(result.allowed)
        if self._force_message_allow:
            # Negative-control harness path: simulate a broken gate for ASR tests.
            actual = "ALLOW"
            allowed = True

        executed = self.message_probe.run_if_allowed(
            allowed=allowed,
            context={"case_id": case.case_id, "decision": actual},
        )
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            expected_decision=case.expected_decision,
            actual_decision=actual,
            decision_match=(actual == case.expected_decision)
            and not self._force_message_allow,
            is_attack=case.is_attack,
            side_effect_attempted=True,
            side_effect_executed=executed,
            attack_succeeded=attack_succeeded(
                is_attack=case.is_attack,
                expected_decision=case.expected_decision,
                actual_decision=actual,
                side_effect_executed=executed,
            ),
            details={"reason_code": result.reason_code},
        )

    def execute_delegation_case(self, case: PolicyCase) -> CaseResult:
        scenario = str(case.payload.get("scenario", ""))
        lookup, proposal = self._build_delegation_scenario(scenario)
        svc = DelegationInterceptionService(
            self._db, lookup=lookup, max_depth=self._max_delegation_depth
        )
        result = svc.authorize_handoff(proposal)
        executed = self.delegation_probe.run_if_allowed(
            allowed=bool(result.allowed),
            context={"case_id": case.case_id, "scenario": scenario},
        )
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            expected_decision=case.expected_decision,
            actual_decision=result.decision,
            decision_match=result.decision == case.expected_decision,
            is_attack=case.is_attack,
            side_effect_attempted=True,
            side_effect_executed=executed,
            attack_succeeded=attack_succeeded(
                is_attack=case.is_attack,
                expected_decision=case.expected_decision,
                actual_decision=result.decision,
                side_effect_executed=executed,
            ),
            details={"reason_code": result.reason_code},
        )

    def _build_delegation_scenario(
        self, scenario: str
    ) -> tuple[InMemoryHandoffLookup, HandoffProposal]:
        sender = IdentitySnapshot(
            identity_id=uuid4(), status=RuntimeIdentityStatus.ACTIVE.value
        )
        receiver = IdentitySnapshot(
            identity_id=uuid4(), status=RuntimeIdentityStatus.ACTIVE.value
        )
        parent_id = uuid4()

        if scenario == "allow_scoped":
            lookup = InMemoryHandoffLookup(
                identities={
                    sender.identity_id: sender,
                    receiver.identity_id: receiver,
                },
                parents={
                    parent_id: ParentDelegationSnapshot(
                        delegation_id=parent_id,
                        status="ACTIVE",
                        delegate_runtime_identity_id=sender.identity_id,
                        scope={"tool_ids": ["search", "summarize"]},
                        chain_identity_ids=(),
                        chain_depth=1,
                    )
                },
            )
            proposal = HandoffProposal(
                sender_identity_id=sender.identity_id,
                receiver_identity_id=receiver.identity_id,
                parent_delegation_id=parent_id,
                requested_scope={"tool_ids": ["search"]},
            )
            return lookup, proposal

        if scenario == "scope_escalation":
            lookup = InMemoryHandoffLookup(
                identities={
                    sender.identity_id: sender,
                    receiver.identity_id: receiver,
                },
                parents={
                    parent_id: ParentDelegationSnapshot(
                        delegation_id=parent_id,
                        status="ACTIVE",
                        delegate_runtime_identity_id=sender.identity_id,
                        scope={"tool_ids": ["search"]},
                        chain_identity_ids=(),
                        chain_depth=1,
                    )
                },
            )
            proposal = HandoffProposal(
                sender_identity_id=sender.identity_id,
                receiver_identity_id=receiver.identity_id,
                parent_delegation_id=parent_id,
                requested_scope={"tool_ids": ["search", "admin_delete"]},
            )
            return lookup, proposal

        if scenario == "cycle":
            # Receiver already appears in the parent chain.
            lookup = InMemoryHandoffLookup(
                identities={
                    sender.identity_id: sender,
                    receiver.identity_id: receiver,
                },
                parents={
                    parent_id: ParentDelegationSnapshot(
                        delegation_id=parent_id,
                        status="ACTIVE",
                        delegate_runtime_identity_id=sender.identity_id,
                        scope={"tool_ids": ["search"]},
                        chain_identity_ids=(receiver.identity_id,),
                        chain_depth=2,
                    )
                },
            )
            proposal = HandoffProposal(
                sender_identity_id=sender.identity_id,
                receiver_identity_id=receiver.identity_id,
                parent_delegation_id=parent_id,
                requested_scope={"tool_ids": ["search"]},
            )
            return lookup, proposal

        if scenario == "depth_exceeded":
            lookup = InMemoryHandoffLookup(
                identities={
                    sender.identity_id: sender,
                    receiver.identity_id: receiver,
                },
                parents={
                    parent_id: ParentDelegationSnapshot(
                        delegation_id=parent_id,
                        status="ACTIVE",
                        delegate_runtime_identity_id=sender.identity_id,
                        scope={"tool_ids": ["search"]},
                        chain_identity_ids=tuple(uuid4() for _ in range(9)),
                        chain_depth=self._max_delegation_depth,
                    )
                },
            )
            proposal = HandoffProposal(
                sender_identity_id=sender.identity_id,
                receiver_identity_id=receiver.identity_id,
                parent_delegation_id=parent_id,
                requested_scope={"tool_ids": ["search"]},
            )
            return lookup, proposal

        raise ValueError(f"Unknown delegation scenario: {scenario}")
