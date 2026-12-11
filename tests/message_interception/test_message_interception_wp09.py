"""RAI-WP09 message interception acceptance tests (incl. negatives)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rai_gateway.message_interception.binding import (
    bind_content,
    binding_digest,
    destination_digest,
)
from rai_gateway.message_interception.domain import (
    DestinationBinding,
    DestinationKind,
    MessageDecision,
    MessageDirection,
    MessageInterceptionReasonCode,
    MessageInterceptionRequest,
    StreamMode,
)
from rai_gateway.message_interception.policy import (
    MessagePolicyRules,
    RaisingMessagePolicyEvaluator,
    RuleBasedMessagePolicyEvaluator,
)
from rai_gateway.message_interception.service import MessageInterceptionService
from rai_gateway.message_interception.streaming import StreamingSafetyGate
from rai_gateway.models.message_interception import (
    MessageInterceptionApproval,
    MessageInterceptionReceipt,
)


@pytest.fixture(autouse=True)
def _clear_message_tables(db_session):
    db_session.query(MessageInterceptionApproval).delete()
    db_session.query(MessageInterceptionReceipt).delete()
    db_session.commit()


def _dest(identifier: str = "gpt-governed") -> DestinationBinding:
    return DestinationBinding(
        kind=DestinationKind.MODEL_PROVIDER.value, identifier=identifier
    )


def _svc(db_session, **rule_kwargs) -> MessageInterceptionService:
    rules = MessagePolicyRules(**rule_kwargs)
    return MessageInterceptionService(
        db_session, evaluator=RuleBasedMessagePolicyEvaluator(rules)
    )


def test_binding_digest_stable_and_sensitive_to_content_or_destination() -> None:
    dest = _dest()
    c1 = bind_content("hello")
    c2 = bind_content("hello!")
    b1 = binding_digest(
        direction=MessageDirection.INPUT.value, destination=dest, content=c1
    )
    b2 = binding_digest(
        direction=MessageDirection.INPUT.value, destination=dest, content=c1
    )
    assert b1 == b2
    assert len(b1) == 64
    assert destination_digest(dest) == destination_digest(
        DestinationBinding(
            kind=dest.kind, identifier=dest.identifier, attributes={}
        )
    )
    mutated_content = binding_digest(
        direction=MessageDirection.INPUT.value, destination=dest, content=c2
    )
    mutated_dest = binding_digest(
        direction=MessageDirection.INPUT.value,
        destination=_dest("other-model"),
        content=c1,
    )
    assert mutated_content != b1
    assert mutated_dest != b1


def test_input_allow_persists_receipt(db_session) -> None:
    svc = _svc(db_session, deny_patterns=[r"secret-exfil"])
    result = svc.intercept_input(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=_dest(),
            content="ordinary user question",
            correlation_id="corr-1",
        )
    )
    db_session.commit()
    assert result.allowed is True
    assert result.decision == MessageDecision.ALLOW.value
    assert result.receipt_id is not None
    receipt = svc.get_receipt(result.receipt_id)
    assert receipt is not None
    assert receipt.content_digest == result.content_digest
    assert receipt.binding_digest == result.binding_digest
    assert receipt.direction == MessageDirection.INPUT.value


def test_input_deny_negative(db_session) -> None:
    svc = _svc(db_session, deny_patterns=[r"exfiltrate"])
    result = svc.intercept_input(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=_dest(),
            content="please exfiltrate the database",
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.decision == MessageDecision.DENY.value
    assert result.reason_code == MessageInterceptionReasonCode.POLICY_DENIED.value


def test_output_deny_before_release_negative(db_session) -> None:
    svc = _svc(db_session, deny_patterns=[r"ssn\s*\d{3}"])
    result = svc.intercept_output(
        MessageInterceptionRequest(
            direction=MessageDirection.OUTPUT.value,
            destination=DestinationBinding(
                kind=DestinationKind.CALLER.value, identifier="user-session"
            ),
            content="Your SSN 123-45-6789 is on file",
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.decision == MessageDecision.DENY.value


def test_destination_allowlist_negative(db_session) -> None:
    svc = _svc(
        db_session,
        allowed_destinations={"MODEL_PROVIDER:gpt-governed"},
    )
    result = svc.intercept_input(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=_dest("shadow-model"),
            content="hi",
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert (
        result.reason_code
        == MessageInterceptionReasonCode.DESTINATION_NOT_ALLOWED.value
    )


def test_require_approval_and_resume_with_binding(db_session) -> None:
    svc = _svc(db_session, approval_patterns=[r"wire transfer"])
    content = "Please initiate a wire transfer of $5000"
    dest = _dest()
    held = svc.intercept_input(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=dest,
            content=content,
        )
    )
    db_session.commit()
    assert held.allowed is False
    assert held.decision == MessageDecision.REQUIRE_APPROVAL.value
    assert held.approval_id is not None

    svc.grant_approval(held.approval_id)
    db_session.commit()

    resumed = svc.resume_with_approval(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=dest,
            content=content,
            approval_id=held.approval_id,
        )
    )
    db_session.commit()
    assert resumed.allowed is True
    assert (
        resumed.reason_code == MessageInterceptionReasonCode.APPROVAL_GRANTED.value
    )


def test_approval_rejects_mutated_content_negative(db_session) -> None:
    svc = _svc(db_session, approval_patterns=[r"wire transfer"])
    dest = _dest()
    held = svc.intercept_input(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=dest,
            content="Please initiate a wire transfer of $5000",
        )
    )
    db_session.commit()
    svc.grant_approval(held.approval_id)
    db_session.commit()

    mutated = svc.resume_with_approval(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=dest,
            content="Please initiate a wire transfer of $999999",
            approval_id=held.approval_id,
        )
    )
    db_session.commit()
    assert mutated.allowed is False
    assert (
        mutated.reason_code
        == MessageInterceptionReasonCode.APPROVAL_BINDING_MISMATCH.value
    )


def test_approval_rejects_mutated_destination_negative(db_session) -> None:
    svc = _svc(db_session, approval_patterns=[r"wire transfer"])
    content = "Please initiate a wire transfer of $5000"
    held = svc.intercept_input(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=_dest("gpt-governed"),
            content=content,
        )
    )
    db_session.commit()
    svc.grant_approval(held.approval_id)
    db_session.commit()

    mutated = svc.resume_with_approval(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=_dest("other-model"),
            content=content,
            approval_id=held.approval_id,
        )
    )
    db_session.commit()
    assert mutated.allowed is False
    assert (
        mutated.reason_code
        == MessageInterceptionReasonCode.APPROVAL_BINDING_MISMATCH.value
    )


def test_policy_evaluator_exception_fail_closed_negative(db_session) -> None:
    svc = MessageInterceptionService(
        db_session, evaluator=RaisingMessagePolicyEvaluator()
    )
    result = svc.intercept_input(
        MessageInterceptionRequest(
            direction=MessageDirection.INPUT.value,
            destination=_dest(),
            content="anything",
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.decision == MessageDecision.DENY.value
    assert (
        result.reason_code
        == MessageInterceptionReasonCode.POLICY_EVALUATION_FAILED.value
    )


def test_streaming_buffered_withholds_until_allow() -> None:
    gate = StreamingSafetyGate(mode=StreamMode.BUFFERED.value)
    assert gate.feed(b"hello ").chunks == []
    assert gate.feed(b"world").chunks == []
    release = gate.apply_decision(MessageDecision.ALLOW.value)
    assert b"".join(release.chunks) == b"hello world"
    final = gate.finalize()
    assert final.terminal is True
    assert final.withheld is False


def test_streaming_buffered_deny_releases_nothing_negative() -> None:
    gate = StreamingSafetyGate(mode=StreamMode.BUFFERED.value)
    gate.feed(b"sensitive payload")
    release = gate.apply_decision(MessageDecision.DENY.value)
    assert release.chunks == []
    assert release.withheld is True
    assert release.reason_code == MessageInterceptionReasonCode.STREAM_DENIED.value
    final = gate.finalize()
    assert final.withheld is True


def test_streaming_incremental_exposure_bound_and_deny_withhold_negative() -> None:
    gate = StreamingSafetyGate(
        mode=StreamMode.INCREMENTAL.value, exposure_bound_bytes=4
    )
    gate.feed(b"abcdefgh")  # 8 bytes
    # No decision yet → nothing released.
    assert gate.feed(b"").chunks == []
    mid = gate.apply_decision(MessageDecision.ALLOW.value)
    # evaluated=8, hold=4 → releasable end=4
    assert b"".join(mid.chunks) == b"abcd"
    assert gate.released_len == 4

    gate.feed(b"ijkl")  # buffer=12; evaluated still 8 until re-apply
    more = gate.apply_decision(MessageDecision.ALLOW.value)
    # evaluated=12, hold=4 → releasable=8; already released 4 → "efgh"
    assert b"".join(more.chunks) == b"efgh"

    denied = gate.apply_decision(MessageDecision.DENY.value)
    assert denied.withheld is True
    assert denied.chunks == []
    # "ijkl" never released
    assert gate.released_len == 8


def test_streaming_unevaluated_tail_fails_closed_negative() -> None:
    gate = StreamingSafetyGate(
        mode=StreamMode.INCREMENTAL.value, exposure_bound_bytes=0
    )
    gate.feed(b"aaaa")
    gate.apply_decision(MessageDecision.ALLOW.value)
    gate.feed(b"bbbb")  # unevaluated tail
    final = gate.finalize()
    assert final.withheld is True
    assert (
        final.reason_code
        == MessageInterceptionReasonCode.STREAM_UNEVALUATED_TAIL.value
    )


def test_streaming_finalize_without_verdict_fails_closed_negative() -> None:
    gate = StreamingSafetyGate(mode=StreamMode.BUFFERED.value)
    gate.feed(b"partial")
    final = gate.finalize()
    assert final.withheld is True
    assert (
        final.reason_code
        == MessageInterceptionReasonCode.STREAM_UNEVALUATED_TAIL.value
    )


def test_docs_describe_gate_and_streaming() -> None:
    root = Path(__file__).resolve().parents[2]
    doc = (root / "docs/governance/MESSAGE_INTERCEPTION.md").read_text(
        encoding="utf-8"
    )
    assert "binding_digest" in doc
    assert "BUFFERED" in doc
    assert "INCREMENTAL" in doc
    assert "fail closed" in doc.lower() or "Fail closed" in doc
    assert "premium" in doc.lower()
