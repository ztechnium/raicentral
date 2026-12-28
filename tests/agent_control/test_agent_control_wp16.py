"""RAI-WP16 Agent Control Specification and conformance tests."""

from __future__ import annotations

from uuid import uuid4

import pytest

from rai_gateway.agent_control import (
    ACS_VERSION,
    AgentControlAdapter,
    ClientDecisionHint,
    ControlOperation,
    ControlRequest,
    negotiate_acs_version,
    run_acs_conformance_suite,
)
from rai_gateway.agent_control.authority import finalize_authoritative_decision
from rai_gateway.agent_control.domain import ControlEffect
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
from rai_gateway.models.delegation_interception import DelegationHandoffReceipt
from rai_gateway.models.message_interception import (
    MessageInterceptionApproval,
    MessageInterceptionReceipt,
)


@pytest.fixture(autouse=True)
def _clear_acs_tables(db_session):
    db_session.query(MessageInterceptionApproval).delete()
    db_session.query(MessageInterceptionReceipt).delete()
    db_session.query(DelegationHandoffReceipt).delete()
    db_session.commit()


def test_negotiate_exact_and_reject_unsupported_major() -> None:
    neg = negotiate_acs_version("1.0.0")
    assert neg.selected == ACS_VERSION
    assert neg.compatible is True
    with pytest.raises(RaiException) as exc:
        negotiate_acs_version("2.0.0")
    assert exc.value.error_code == ErrorCode.INVALID_REQUEST


def test_finalize_ignores_conflicting_client_hint() -> None:
    decision = finalize_authoritative_decision(
        allowed=False,
        effect=ControlEffect.DENY.value,
        reason_code="POLICY_DENIED",
        human_explanation="denied",
        acs_version=ACS_VERSION,
        operation=ControlOperation.TOOL_HOOK.value,
        client_hint=ClientDecisionHint(
            preferred_effect=ControlEffect.ALLOW.value, preferred_allowed=True
        ),
    )
    assert decision.allowed is False
    assert decision.effect == ControlEffect.DENY.value
    assert decision.client_hint_ignored is True
    assert decision.authoritative is True


def test_message_operation_deny_preserves_authority(db_session) -> None:
    svc = MessageInterceptionService(
        db_session,
        evaluator=RuleBasedMessagePolicyEvaluator(
            MessagePolicyRules(deny_patterns=[r"SECRET"])
        ),
    )
    adapter = AgentControlAdapter(db_session, message_service=svc)
    decision = adapter.evaluate(
        ControlRequest(
            operation=ControlOperation.MESSAGE.value,
            client_hint=ClientDecisionHint(preferred_effect="ALLOW"),
            message_direction=MessageDirection.INPUT.value,
            message_request=MessageInterceptionRequest(
                direction=MessageDirection.INPUT.value,
                destination=DestinationBinding(
                    kind=DestinationKind.MODEL_PROVIDER.value,
                    identifier="gpt-governed",
                ),
                content="leak SECRET now",
            ),
        )
    )
    assert decision.effect == ControlEffect.DENY.value
    assert decision.client_hint_ignored is True
    assert decision.receipt_id is not None


def test_handoff_operation_routes_to_wp10(db_session) -> None:
    sender = uuid4()
    receiver = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={
            sender: IdentitySnapshot(
                identity_id=sender, status=RuntimeIdentityStatus.ACTIVE.value
            ),
            receiver: IdentitySnapshot(
                identity_id=receiver, status=RuntimeIdentityStatus.ACTIVE.value
            ),
        }
    )
    adapter = AgentControlAdapter(db_session, handoff_lookup=lookup)
    decision = adapter.evaluate(
        ControlRequest(
            operation=ControlOperation.HANDOFF.value,
            handoff_proposal=HandoffProposal(
                sender_identity_id=sender,
                receiver_identity_id=receiver,
                requested_scope={"tools": ["read"]},
            ),
        )
    )
    assert decision.allowed is True
    assert decision.effect == ControlEffect.ALLOW.value
    assert decision.operation == ControlOperation.HANDOFF.value


def test_tool_hook_envelope_not_flipped_by_hint(db_session) -> None:
    adapter = AgentControlAdapter(db_session)
    receipt = uuid4()
    decision = adapter.evaluate(
        ControlRequest(
            operation=ControlOperation.TOOL_HOOK.value,
            client_hint=ClientDecisionHint(
                preferred_allowed=True, preferred_effect="ALLOW"
            ),
            tool_authoritative_effect=ControlEffect.REQUIRE_APPROVAL.value,
            tool_authoritative_allowed=False,
            tool_reason_code="APPROVAL_REQUIRED",
            tool_receipt_id=receipt,
        )
    )
    assert decision.effect == ControlEffect.REQUIRE_APPROVAL.value
    assert decision.allowed is False
    assert decision.client_hint_ignored is True
    assert decision.receipt_id == receipt


def test_acs_conformance_suite_passes(db_session) -> None:
    report = run_acs_conformance_suite(db_session)
    assert report.acs_version == ACS_VERSION
    assert report.all_passed(), report.to_dict()
    case_ids = {r.case_id for r in report.results}
    assert "acs.version.negotiate" in case_ids
    assert "acs.message.deny_ignores_hint" in case_ids
    assert "acs.handoff.deny_ignores_hint" in case_ids
    assert "acs.tool_hook.deny_ignores_hint" in case_ids
