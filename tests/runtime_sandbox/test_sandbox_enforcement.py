"""Open sandbox sessions constrain real tool calls through the gateway."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from rai_gateway.runtime_sandbox import enforcement
from rai_gateway.runtime_sandbox.service import RuntimeSandboxService


@pytest.fixture()
def call(client, runtime_stack):
    def _call(parameters: dict) -> dict:
        return client.post(
            "/v1/runtime/actions/authorize",
            headers={"X-RAI-Agent-Key": runtime_stack["credential_secret"]},
            json={
                "integration_id": str(runtime_stack["mcp"].id),
                "tool_id": str(runtime_stack["submit_tool"].id),
                "parameters": parameters,
            },
        ).json()

    return _call


@pytest.fixture()
def session(db_session, runtime_stack) -> dict:
    service = RuntimeSandboxService(db_session)
    profile = service.create_profile(
        profile_key=f"p-{uuid4().hex[:8]}",
        name="Jail",
        created_by="tester",
        constraints={
            "allowed_path_roots": ["/sandbox"],
            "network_mode": "ALLOWLIST",
            "network_allowlist": ["api.allowed.example"],
        },
    )
    return service.open_session(
        profile_id=UUID(profile["id"]),
        runtime_identity_id=runtime_stack["identity"].id,
        created_by="tester",
    )


def test_no_session_means_no_constraint(call) -> None:
    assert call({"path": "/etc/passwd"})["allowed"] is True


@pytest.mark.parametrize(
    "parameters",
    [
        {"path": "/etc/passwd"},
        {"options": {"file_path": "/sandbox/../etc/passwd"}},
        {"items": [{"url": "https://evil.example/x"}]},
        {"note": "https://evil.example/x"},
        {"note": "file:///etc/passwd"},
        {"command": "ls"},
        {"cmd": ["ls", "-l"]},
    ],
)
def test_open_session_denies(call, session, parameters) -> None:
    result = call(parameters)
    assert result["allowed"] is False
    assert result["reason_code"] == "SANDBOX_DENIED"


def test_open_session_allows_inside_the_profile(call, session, db_session) -> None:
    assert call({"path": "/sandbox/a.txt", "url": "https://api.allowed.example/"})[
        "allowed"
    ]
    RuntimeSandboxService(db_session).close_session(UUID(session["id"]))
    assert call({"path": "/etc/passwd"})["allowed"] is True


def test_evaluation_error_fails_closed(call, session, monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise RuntimeError("x")

    monkeypatch.setattr(enforcement, "extract_actions", broken)
    assert call({"path": "/sandbox/a"})["reason_code"] == "SANDBOX_UNAVAILABLE"
