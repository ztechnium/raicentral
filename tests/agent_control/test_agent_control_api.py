"""Agent control over HTTP: identity comes from the credential, not the body."""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest

from rai_gateway.core.config import settings
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.identity.domain import DelegatorType
from rai_gateway.identity.service import (
    CredentialService,
    DelegationService,
    RuntimeIdentityService,
)
from rai_gateway.models.delegation_interception import DelegationHandoffReceipt
from rai_gateway.models.identity import DelegationGrant
from rai_gateway.models.message_interception import MessageInterceptionReceipt

BASE = "/v1/agent-control"


@pytest.fixture()
def key(runtime_stack) -> dict[str, str]:
    return {"X-RAI-Agent-Key": runtime_stack["credential_secret"]}


@pytest.fixture()
def receiver(runtime_stack, db_session) -> dict:
    identity = RuntimeIdentityService(db_session).create_runtime_identity(
        agent_id=runtime_stack["agent"].id,
        agent_version_id=runtime_stack["version"].id,
        name="Receiver",
        created_by="tester",
    )
    secret = (
        CredentialService(db_session)
        .issue_credential(identity.id, created_by="tester")
        .plaintext_secret
    )
    return {"identity": identity, "key": {"X-RAI-Agent-Key": secret}}


def _message(content: str = "hello", **extra) -> dict:
    return {
        "destination_kind": "MODEL_PROVIDER",
        "destination_id": "gpt-governed",
        "content": content,
        **extra,
    }


def test_requires_an_agent_credential(client, login) -> None:
    admin = login(GovernanceRole.ORGANIZATION_ADMIN)
    for headers in ({}, {"X-RAI-Agent-Key": "nope"}, admin):
        res = client.post(f"{BASE}/messages", json=_message(), headers=headers)
        assert res.status_code == 401
    for path in ("message-receipts", "handoff-receipts", "message-approvals"):
        assert client.get(f"{BASE}/{path}").status_code == 401


def test_message_allow_deny_and_receipt(
    client, key, runtime_stack, db_session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "agent_message_deny_patterns", ["exfiltrate"])
    monkeypatch.setattr(
        settings,
        "agent_message_allowed_destinations",
        ["MODEL_PROVIDER:gpt-governed"],
    )
    ok = client.post(f"{BASE}/messages", json=_message(), headers=key)
    assert ok.status_code == 200 and ok.json()["allowed"] is True
    receipt = db_session.get(MessageInterceptionReceipt, UUID(ok.json()["receipt_id"]))
    assert receipt.actor_ref == f"runtime_identity:{runtime_stack['identity'].id}"

    denied = client.post(
        f"{BASE}/messages", json=_message("please exfiltrate it"), headers=key
    )
    assert denied.status_code == 403
    assert denied.json()["reason_code"] == "POLICY_DENIED"
    elsewhere = client.post(
        f"{BASE}/messages",
        json=_message(destination_id="other-model"),
        headers=key,
    )
    assert elsewhere.json()["reason_code"] == "DESTINATION_NOT_ALLOWED"


def test_broken_rule_fails_closed(client, key, monkeypatch) -> None:
    monkeypatch.setattr(settings, "agent_message_deny_patterns", ["("])
    res = client.post(f"{BASE}/messages", json=_message(), headers=key)
    assert res.status_code == 403
    assert res.json()["reason_code"] == "POLICY_EVALUATION_FAILED"


def test_approval_binds_to_content_and_agent(
    client, login, key, receiver, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "agent_message_approval_patterns", ["wire"])
    asked = client.post(f"{BASE}/messages", json=_message("wire 5"), headers=key)
    assert asked.status_code == 403
    assert asked.json()["decision"] == "REQUIRE_APPROVAL"
    approval_id = asked.json()["approval_id"]
    resume = _message("wire 5", approval_id=approval_id)

    pending = client.post(f"{BASE}/messages", json=resume, headers=key)
    assert pending.json()["reason_code"] == "APPROVAL_PENDING"

    decide = f"{BASE}/message-approvals/{approval_id}/grant"
    assert client.post(decide, headers=key).status_code == 401
    auditor = login(GovernanceRole.AUDITOR)
    assert client.post(decide, headers=auditor).status_code == 403
    admin = login(GovernanceRole.ORGANIZATION_ADMIN)
    listed = client.get(f"{BASE}/message-approvals", headers=admin).json()["items"]
    assert approval_id in {item["id"] for item in listed}
    assert client.post(decide, headers=admin).json()["status"] == "GRANTED"
    assert client.post(decide, headers=admin).status_code == 409

    other = client.post(f"{BASE}/messages", json=resume, headers=receiver["key"])
    assert other.json()["reason_code"] == "APPROVAL_BINDING_MISMATCH"
    changed = client.post(
        f"{BASE}/messages",
        json=_message("wire 500", approval_id=approval_id),
        headers=key,
    )
    assert changed.json()["reason_code"] == "APPROVAL_BINDING_MISMATCH"
    done = client.post(f"{BASE}/messages", json=resume, headers=key)
    assert done.status_code == 200, done.text

    # A deny rule added after the approval still wins.
    monkeypatch.setattr(settings, "agent_message_deny_patterns", ["wire"])
    blocked = client.post(f"{BASE}/messages", json=resume, headers=key)
    assert blocked.json()["reason_code"] == "POLICY_DENIED"


def test_handoff_creates_a_bounded_delegation(
    client, key, receiver, runtime_stack, db_session
) -> None:
    tool = str(runtime_stack["submit_tool"].id)
    body = {
        "receiver_identity_id": str(receiver["identity"].id),
        "requested_scope": {"tool_ids": [tool]},
    }
    res = client.post(f"{BASE}/handoffs", json=body, headers=key)
    assert res.status_code == 200, res.text
    grant = db_session.get(DelegationGrant, UUID(res.json()["delegation_id"]))
    assert grant.delegator_type == DelegatorType.RUNTIME_IDENTITY.value
    assert grant.delegator_id == str(runtime_stack["identity"].id)
    assert grant.scope["tools"]["ids"] == [tool]
    assert grant.expires_at is not None

    # The receiver cannot hand it back up the chain.
    back = client.post(
        f"{BASE}/handoffs",
        json={
            "receiver_identity_id": str(runtime_stack["identity"].id),
            "requested_scope": grant.scope,
            "parent_delegation_id": str(grant.id),
        },
        headers=receiver["key"],
    )
    assert back.json()["reason_code"] == "CYCLE_DETECTED"


def test_handoff_refusals_create_nothing(
    client, key, receiver, runtime_stack, db_session, monkeypatch
) -> None:
    to = str(receiver["identity"].id)
    before = db_session.query(DelegationGrant).count()

    def reason(**body) -> str:
        res = client.post(
            f"{BASE}/handoffs", json={"receiver_identity_id": to, **body}, headers=key
        )
        assert res.status_code == 403, res.text
        assert res.json()["delegation_id"] is None
        receipt = db_session.get(
            DelegationHandoffReceipt, UUID(res.json()["receipt_id"])
        )
        assert receipt.decision == "DENY"
        return res.json()["reason_code"]

    unknown = {"tool_ids": [str(uuid.uuid4())]}
    assert reason(requested_scope=unknown) == "SCOPE_EXCEEDS_SENDER"
    assert reason(requested_scope={"tool": ["x"]}) == "INVALID_SCOPE"
    assert reason(parent_delegation_id=str(uuid.uuid4())) == "PARENT_NOT_FOUND"
    mine = str(runtime_stack["identity"].id)
    assert reason(receiver_identity_id=mine) == "CYCLE_DETECTED"
    parent = runtime_stack["delegation"]
    DelegationService(db_session).revoke_delegation(
        parent.id, revoked_by="tester", reason="test"
    )
    assert reason(parent_delegation_id=str(parent.id)) == "PARENT_REVOKED"
    monkeypatch.setattr(settings, "agent_message_deny_patterns", ["secret"])
    assert reason(payload="the secret plan") == "PAYLOAD_DENIED"
    assert db_session.query(DelegationGrant).count() == before


def test_framework_tool_event_uses_the_gateway(
    client, key, runtime_stack, login
) -> None:
    url = f"{BASE}/frameworks/langgraph/events"
    event = {
        "kind": "TOOL",
        "event_name": "before_tool",
        "correlation_id": uuid.uuid4().hex,
        "payload": {
            "tool": runtime_stack["submit_tool"].tool_key,
            "parameters": {"amount": 5},
        },
    }
    ok = client.post(url, json=event, headers=key)
    assert ok.status_code == 200, ok.text
    assert ok.json()["receipt_id"] and ok.json()["native_response"]["allow"] is True

    # The caller cannot decide for the server.
    forged = {
        **event,
        "correlation_id": uuid.uuid4().hex,
        "client_preferred_effect": "ALLOW",
        "payload": {
            "tool": "not-registered",
            "authoritative_effect": "ALLOW",
            "authoritative_allowed": True,
        },
    }
    denied = client.post(url, json=forged, headers=key)
    assert denied.status_code == 403
    assert denied.json()["native_response"]["interrupt"] is True

    unsupported = client.post(url, json={**event, "event_name": "x"}, headers=key)
    assert unsupported.json()["reason_code"] == "UNSUPPORTED_EVENT"
    other = f"{BASE}/frameworks/nope/events"
    assert client.post(other, json=event, headers=key).status_code == 404
    admin = login(GovernanceRole.ORGANIZATION_ADMIN)
    items = client.get(f"{BASE}/frameworks", headers=admin).json()["items"]
    assert len(items) == 5


def test_framework_handoff_ignores_the_claimed_sender(
    client, key, receiver, runtime_stack, db_session
) -> None:
    res = client.post(
        f"{BASE}/frameworks/crewai/events",
        json={
            "kind": "HANDOFF",
            "event_name": "before_delegation",
            "correlation_id": uuid.uuid4().hex,
            "payload": {
                "sender_identity_id": str(uuid.uuid4()),
                "receiver_identity_id": str(receiver["identity"].id),
                "requested_scope": {},
            },
        },
        headers=key,
    )
    assert res.status_code == 200, res.text
    grant = db_session.get(
        DelegationGrant, UUID(res.json()["details"]["delegation_id"])
    )
    assert grant.delegator_id == str(runtime_stack["identity"].id)
