"""RAI-WP10 agent-to-agent delegation interception tests (incl. negatives)."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from rai_gateway.delegation_interception.checks import (
    depth_exceeded,
    intersect_scopes,
    would_create_cycle,
)
from rai_gateway.delegation_interception.domain import (
    HandoffDecision,
    HandoffProposal,
    HandoffReasonCode,
    IdentitySnapshot,
    ParentDelegationSnapshot,
)
from rai_gateway.delegation_interception.service import (
    DelegationInterceptionService,
    InMemoryHandoffLookup,
)
from rai_gateway.identity.domain import RuntimeIdentityStatus
from rai_gateway.models.delegation_interception import DelegationHandoffReceipt


@pytest.fixture(autouse=True)
def _clear_handoff_receipts(db_session):
    db_session.query(DelegationHandoffReceipt).delete()
    db_session.commit()


def _active(uid=None) -> IdentitySnapshot:
    return IdentitySnapshot(
        identity_id=uid or uuid4(), status=RuntimeIdentityStatus.ACTIVE.value
    )


def _svc(db_session, lookup, *, max_depth: int = 10) -> DelegationInterceptionService:
    return DelegationInterceptionService(db_session, lookup=lookup, max_depth=max_depth)


def test_scope_intersection_helpers() -> None:
    parent = {"tool_ids": ["a", "b", "c"]}
    ok, effective = intersect_scopes(parent, {"tool_ids": ["a", "b"]})
    assert ok is True
    assert set(effective["tools"]["ids"]) == {"a", "b"}

    bad, _ = intersect_scopes(parent, {"tool_ids": ["a", "z"]})
    assert bad is False


def test_cycle_and_depth_helpers() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    assert would_create_cycle(chain_identity_ids=(a, b), receiver_identity_id=a) is True
    assert (
        would_create_cycle(chain_identity_ids=(a, b), receiver_identity_id=c) is False
    )
    assert depth_exceeded(parent_chain_depth=10, max_depth=10) is True
    assert depth_exceeded(parent_chain_depth=9, max_depth=10) is False


def test_authorized_handoff_with_parent_and_receipt(db_session) -> None:
    sender = _active()
    receiver = _active()
    parent_id = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={sender.identity_id: sender, receiver.identity_id: receiver},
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
    svc = _svc(db_session, lookup)
    result = svc.authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=receiver.identity_id,
            parent_delegation_id=parent_id,
            requested_scope={"tool_ids": ["search"]},
            correlation_id="handoff-1",
        )
    )
    db_session.commit()
    assert result.allowed is True
    assert result.decision == HandoffDecision.ALLOW
    assert result.reason_code == HandoffReasonCode.HANDOFF_AUTHORIZED
    assert result.receipt_id is not None
    assert result.chain_depth == 2
    receipt = svc.get_receipt(result.receipt_id)
    assert receipt is not None
    assert receipt.correlation_id == "handoff-1"


def test_sender_inactive_negative(db_session) -> None:
    sender = IdentitySnapshot(
        identity_id=uuid4(), status=RuntimeIdentityStatus.SUSPENDED.value
    )
    receiver = _active()
    lookup = InMemoryHandoffLookup(
        identities={sender.identity_id: sender, receiver.identity_id: receiver}
    )
    result = _svc(db_session, lookup).authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=receiver.identity_id,
            requested_scope={},
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.reason_code == HandoffReasonCode.SENDER_IDENTITY_INACTIVE


def test_receiver_inactive_negative(db_session) -> None:
    sender = _active()
    receiver = IdentitySnapshot(
        identity_id=uuid4(), status=RuntimeIdentityStatus.REVOKED.value
    )
    lookup = InMemoryHandoffLookup(
        identities={sender.identity_id: sender, receiver.identity_id: receiver}
    )
    result = _svc(db_session, lookup).authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=receiver.identity_id,
            requested_scope={},
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.reason_code == HandoffReasonCode.RECEIVER_IDENTITY_INACTIVE


def test_revoked_parent_negative(db_session) -> None:
    sender = _active()
    receiver = _active()
    parent_id = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={sender.identity_id: sender, receiver.identity_id: receiver},
        parents={
            parent_id: ParentDelegationSnapshot(
                delegation_id=parent_id,
                status="REVOKED",
                delegate_runtime_identity_id=sender.identity_id,
                scope={"tool_ids": ["search"]},
                chain_depth=1,
            )
        },
    )
    result = _svc(db_session, lookup).authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=receiver.identity_id,
            parent_delegation_id=parent_id,
            requested_scope={"tool_ids": ["search"]},
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.reason_code == HandoffReasonCode.PARENT_REVOKED


def test_scope_exceeds_parent_negative(db_session) -> None:
    sender = _active()
    receiver = _active()
    parent_id = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={sender.identity_id: sender, receiver.identity_id: receiver},
        parents={
            parent_id: ParentDelegationSnapshot(
                delegation_id=parent_id,
                status="ACTIVE",
                delegate_runtime_identity_id=sender.identity_id,
                scope={"tool_ids": ["search"]},
                chain_depth=1,
            )
        },
    )
    result = _svc(db_session, lookup).authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=receiver.identity_id,
            parent_delegation_id=parent_id,
            requested_scope={"tool_ids": ["search", "exfiltrate"]},
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.reason_code == HandoffReasonCode.SCOPE_EXCEEDS_PARENT


def test_depth_exceeded_negative(db_session) -> None:
    sender = _active()
    receiver = _active()
    parent_id = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={sender.identity_id: sender, receiver.identity_id: receiver},
        parents={
            parent_id: ParentDelegationSnapshot(
                delegation_id=parent_id,
                status="ACTIVE",
                delegate_runtime_identity_id=sender.identity_id,
                scope={"tool_ids": ["search"]},
                chain_depth=3,
            )
        },
    )
    result = _svc(db_session, lookup, max_depth=3).authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=receiver.identity_id,
            parent_delegation_id=parent_id,
            requested_scope={"tool_ids": ["search"]},
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.reason_code == HandoffReasonCode.DEPTH_EXCEEDED


def test_cycle_detected_negative(db_session) -> None:
    root = _active()
    sender = _active()
    # Attempt to hand back to root → cycle.
    parent_id = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={
            sender.identity_id: sender,
            root.identity_id: root,
        },
        parents={
            parent_id: ParentDelegationSnapshot(
                delegation_id=parent_id,
                status="ACTIVE",
                delegate_runtime_identity_id=sender.identity_id,
                scope={"tool_ids": ["search"]},
                chain_identity_ids=(root.identity_id,),
                chain_depth=2,
            )
        },
    )
    result = _svc(db_session, lookup).authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=root.identity_id,
            parent_delegation_id=parent_id,
            requested_scope={"tool_ids": ["search"]},
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.reason_code == HandoffReasonCode.CYCLE_DETECTED


def test_sender_must_be_parent_delegate_negative(db_session) -> None:
    sender = _active()
    other = _active()
    receiver = _active()
    parent_id = uuid4()
    lookup = InMemoryHandoffLookup(
        identities={
            sender.identity_id: sender,
            receiver.identity_id: receiver,
            other.identity_id: other,
        },
        parents={
            parent_id: ParentDelegationSnapshot(
                delegation_id=parent_id,
                status="ACTIVE",
                delegate_runtime_identity_id=other.identity_id,
                scope={"tool_ids": ["search"]},
                chain_depth=1,
            )
        },
    )
    result = _svc(db_session, lookup).authorize_handoff(
        HandoffProposal(
            sender_identity_id=sender.identity_id,
            receiver_identity_id=receiver.identity_id,
            parent_delegation_id=parent_id,
            requested_scope={"tool_ids": ["search"]},
        )
    )
    db_session.commit()
    assert result.allowed is False
    assert result.reason_code == HandoffReasonCode.SENDER_NOT_PARENT_DELEGATE


def test_docs_describe_handoff_gate() -> None:
    root = Path(__file__).resolve().parents[2]
    doc = (root / "docs/governance/DELEGATION_INTERCEPTION.md").read_text(
        encoding="utf-8"
    )
    assert "scope" in doc.lower()
    assert "cycle" in doc.lower()
    assert "revok" in doc.lower()
    assert "premium" in doc.lower()
