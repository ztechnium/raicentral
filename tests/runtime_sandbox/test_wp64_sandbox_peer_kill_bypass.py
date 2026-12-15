"""RAI-WP64: sandbox isolation, peer trust, kill switch, escape/bypass tests."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from rai_gateway.identity.domain import RuntimeIdentityStatus
from rai_gateway.identity.service import RuntimeIdentityService
from rai_gateway.models.network_bypass import RuntimeAttestationState
from rai_gateway.models.risk_intelligence import RiskState
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.runtime_sandbox.domain import (
    AuthorizeDecision,
    DenyReason,
    EscapeClass,
    PeerTrustReason,
    PeerTrustResult,
)
from rai_gateway.runtime_sandbox.errors import (
    SandboxDeniedError,
    SandboxNotFoundError,
)
from rai_gateway.runtime_sandbox.escape import classify_action, path_is_within_roots
from rai_gateway.runtime_sandbox.service import RuntimeSandboxService


@pytest.fixture()
def registry(db_session) -> RegistryService:
    return RegistryService(db_session)


@pytest.fixture()
def sandbox_stack(registry: RegistryService, db_session) -> dict:
    suffix = uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp64-sys-{suffix}",
        name="WP64 Sandbox AI",
        created_by="tester",
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")

    agent = registry.create_agent(
        system.id,
        agent_key=f"wp64-agent-{suffix}",
        name="Sandbox Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")

    version = registry.create_agent_version(agent.id, created_by="tester")
    for status in (AgentVersionStatus.UNDER_REVIEW, AgentVersionStatus.APPROVED):
        registry.transition_agent_version(version.id, status.value, updated_by="tester")

    identity_svc = RuntimeIdentityService(db_session)
    left = identity_svc.create_runtime_identity(
        agent_id=agent.id,
        agent_version_id=version.id,
        name="WP64 Left",
        created_by="tester",
    )
    right = identity_svc.create_runtime_identity(
        agent_id=agent.id,
        agent_version_id=version.id,
        name="WP64 Right",
        created_by="tester",
    )
    return {
        "system": system,
        "agent": agent,
        "version": version,
        "left": left,
        "right": right,
    }


@pytest.fixture()
def sandbox(db_session) -> RuntimeSandboxService:
    return RuntimeSandboxService(db_session)


def test_path_classifier_rejects_escape():
    roots = ["/sandbox"]
    assert path_is_within_roots("/sandbox/data.txt", roots)
    assert not path_is_within_roots("/sandbox/../etc/passwd", roots)
    assert not path_is_within_roots("/etc/passwd", roots)
    assert not path_is_within_roots("../../etc/passwd", roots)


def test_profile_and_session_open(sandbox: RuntimeSandboxService, sandbox_stack):
    profile = sandbox.create_profile(
        profile_key=f"default-{uuid4().hex[:6]}",
        name="Default sandbox",
        created_by="tester",
        constraints={
            "allowed_path_roots": ["/sandbox"],
            "network_mode": "ALLOWLIST",
            "network_allowlist": ["api.allowed.example"],
            "allow_shell": False,
            "allow_env_read": False,
            "allow_process": False,
        },
    )
    assert profile["status"] == "ACTIVE"

    session = sandbox.open_session(
        profile_id=UUID(profile["id"]),
        runtime_identity_id=sandbox_stack["left"].id,
        ai_system_id=sandbox_stack["system"].id,
        created_by="tester",
    )
    assert session["status"] == "ACTIVE"
    assert session["runtime_identity_id"] == str(sandbox_stack["left"].id)

    fetched = sandbox.get_session(UUID(session["id"]))
    assert fetched["id"] == session["id"]


def test_unknown_profile_and_session_negative(sandbox: RuntimeSandboxService):
    with pytest.raises(SandboxNotFoundError):
        sandbox.get_profile(uuid4())
    with pytest.raises(SandboxNotFoundError):
        sandbox.get_session(uuid4())


def test_peer_verify_trusted_and_denied(
    sandbox: RuntimeSandboxService, sandbox_stack, db_session
):
    left = sandbox_stack["left"]
    right = sandbox_stack["right"]

    ok = sandbox.verify_peer(
        left_runtime_identity_id=left.id,
        right_runtime_identity_id=right.id,
        created_by="tester",
    )
    assert ok["result"] == PeerTrustResult.TRUSTED.value
    assert ok["reason_code"] == PeerTrustReason.BOTH_ACTIVE.value

    # Suspend peer → DENIED
    right.status = RuntimeIdentityStatus.SUSPENDED.value
    db_session.commit()
    denied = sandbox.verify_peer(
        left_runtime_identity_id=left.id,
        right_runtime_identity_id=right.id,
        created_by="tester",
    )
    assert denied["result"] == PeerTrustResult.DENIED.value
    assert denied["reason_code"] in {
        PeerTrustReason.IDENTITY_NOT_ACTIVE.value,
        PeerTrustReason.KILL_SWITCH.value,
    }

    # Restore and set attestation bypass
    right.status = RuntimeIdentityStatus.ACTIVE.value
    db_session.add(
        RuntimeAttestationState(
            runtime_identity_id=right.id,
            status="BYPASS_DETECTED",
        )
    )
    db_session.commit()
    bypass = sandbox.verify_peer(
        left_runtime_identity_id=left.id,
        right_runtime_identity_id=right.id,
        created_by="tester",
    )
    assert bypass["result"] == PeerTrustResult.DENIED.value
    assert bypass["reason_code"] == PeerTrustReason.ATTESTATION_BYPASS.value


def test_escape_bypass_negatives(sandbox: RuntimeSandboxService, sandbox_stack):
    profile = sandbox.create_profile(
        profile_key=f"strict-{uuid4().hex[:6]}",
        name="Strict",
        created_by="tester",
        constraints={
            "allowed_path_roots": ["/sandbox"],
            "network_mode": "ALLOWLIST",
            "network_allowlist": ["api.allowed.example"],
            "allow_shell": False,
            "allow_env_read": False,
            "allow_process": False,
        },
    )
    session = sandbox.open_session(
        profile_id=UUID(profile["id"]),
        runtime_identity_id=sandbox_stack["left"].id,
        ai_system_id=sandbox_stack["system"].id,
        created_by="tester",
    )
    sid = UUID(session["id"])

    path_ok = sandbox.authorize_action(
        session_id=sid, action_kind="FILE_READ", path="/sandbox/notes.txt"
    )
    assert path_ok["decision"] == AuthorizeDecision.ALLOW.value

    path_escape = sandbox.authorize_action(
        session_id=sid, action_kind="FILE_READ", path="/sandbox/../etc/passwd"
    )
    assert path_escape["decision"] == AuthorizeDecision.DENY.value
    assert path_escape["escape_class"] == EscapeClass.PATH_ESCAPE.value

    net_escape = sandbox.authorize_action(
        session_id=sid,
        action_kind="NETWORK",
        network_target="https://evil.example/v1",
    )
    assert net_escape["decision"] == AuthorizeDecision.DENY.value
    assert net_escape["reason_code"] == DenyReason.NETWORK_ESCAPE.value

    shell_escape = sandbox.authorize_action(session_id=sid, action_kind="SHELL")
    assert shell_escape["decision"] == AuthorizeDecision.DENY.value
    assert shell_escape["escape_class"] == EscapeClass.SHELL_ESCAPE.value

    env_escape = sandbox.authorize_action(
        session_id=sid, action_kind="ENV_READ", env_key="SECRET"
    )
    assert env_escape["decision"] == AuthorizeDecision.DENY.value
    assert env_escape["escape_class"] == EscapeClass.ENV_ESCAPE.value

    # Pure classifier unit check for DENY_ALL network
    denied_all = classify_action(
        action_kind="NETWORK",
        constraints={"network_mode": "DENY_ALL", "network_allowlist": []},
        network_target="api.allowed.example",
    )
    assert denied_all["decision"] == AuthorizeDecision.DENY.value


def test_kill_switch_blocks_session_and_authorize(
    sandbox: RuntimeSandboxService, sandbox_stack, db_session, registry: RegistryService
):
    profile = sandbox.create_profile(
        profile_key=f"ks-{uuid4().hex[:6]}",
        name="Kill switch profile",
        created_by="tester",
    )
    system = sandbox_stack["system"]
    left = sandbox_stack["left"]

    # Open while healthy
    session = sandbox.open_session(
        profile_id=UUID(profile["id"]),
        runtime_identity_id=left.id,
        ai_system_id=system.id,
        created_by="tester",
    )
    sid = UUID(session["id"])

    # Emergency-stop the system via STOPPED + risk dimension
    registry.transition_ai_system(
        system.id, AISystemStatus.STOPPED.value, updated_by="tester"
    )
    db_session.add(
        RiskState(
            ai_system_id=system.id,
            scope_type="AI_SYSTEM",
            scope_id=str(system.id),
            current_level="CRITICAL",
            dimensions={"emergency_stopped": True},
            monitoring_status="ACTIVE",
        )
    )
    db_session.commit()

    with pytest.raises(SandboxDeniedError):
        sandbox.open_session(
            profile_id=UUID(profile["id"]),
            runtime_identity_id=left.id,
            ai_system_id=system.id,
            created_by="tester",
        )

    auth = sandbox.authorize_action(
        session_id=sid, action_kind="FILE_READ", path="/sandbox/ok.txt"
    )
    assert auth["decision"] == AuthorizeDecision.DENY.value
    assert auth["reason_code"] == DenyReason.KILL_SWITCH.value


def test_suspended_identity_blocks_session_open(
    sandbox: RuntimeSandboxService, sandbox_stack, db_session
):
    profile = sandbox.create_profile(
        profile_key=f"susp-{uuid4().hex[:6]}",
        name="Suspend profile",
        created_by="tester",
    )
    left = sandbox_stack["left"]
    left.status = RuntimeIdentityStatus.SUSPENDED.value
    db_session.commit()

    with pytest.raises(SandboxDeniedError):
        sandbox.open_session(
            profile_id=UUID(profile["id"]),
            runtime_identity_id=left.id,
            ai_system_id=sandbox_stack["system"].id,
            created_by="tester",
        )
