"""MCP tool calls: reused connections, no database hold, evidence after the response."""

from __future__ import annotations

import socket
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from rai_gateway.core.config import settings
from rai_gateway.core.deferred import DeferredWriter
from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.runtime_enforcement.adapters import mcp as mcp_adapter
from rai_gateway.runtime_enforcement.domain import RuntimeActionRequest
from rai_gateway.runtime_enforcement.repository import RuntimeEnforcementRepository
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService

HOST = "tools.example.com"
PUBLIC = "93.184.216.34"


@pytest.fixture()
def tool_server(monkeypatch):
    """Keep-alive tool server on loopback that records connections and cookies."""
    state = SimpleNamespace(connections=0, cookies=[], during_call=lambda: None)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            state.connections += 1
            super().setup()

        def do_POST(self):
            state.cookies.append(self.headers["Cookie"])
            self.rfile.read(int(self.headers["Content-Length"]))
            state.during_call()
            self.send_response(200)
            self.send_header("Set-Cookie", "session=agent-a; Path=/")
            self.send_header("Content-Length", "11")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, *_args):
            pass

    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setattr(settings, "mcp_allow_http", True)
    monkeypatch.setattr(settings, "mcp_allow_private_hosts", True)
    monkeypatch.setattr(settings, "mcp_allowed_hosts", None)
    mcp_adapter.close_clients()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.port = server.server_port
    state.url = f"http://127.0.0.1:{server.server_port}/invoke"
    yield state
    mcp_adapter.close_clients()
    server.shutdown()
    server.server_close()


@pytest.fixture()
def call(db_session, runtime_stack, tool_server):
    runtime_stack["mcp"].endpoint_reference = tool_server.url
    db_session.commit()

    def run(*, deferred=None, correlation_id=None, client_context=None):
        service = RuntimeEnforcementService(db_session, deferred=deferred)
        return service.enforce_and_execute(
            RuntimeActionRequest(
                integration_type="mcp",
                integration_id=runtime_stack["mcp"].id,
                tool_id=runtime_stack["submit_tool"].id,
                delegation_id=runtime_stack["delegation"].id,
                parameters={"amount": 5},
                correlation_id=correlation_id,
                client_context=client_context,
            ),
            credential_secret=runtime_stack["credential_secret"],
        )

    return run


def test_calls_reuse_one_connection_and_share_no_cookies(call, tool_server):
    for _ in range(3):
        assert call().execution_status == "SUCCEEDED"
    assert tool_server.connections == 1
    assert tool_server.cookies == [None, None, None]


def test_no_database_transaction_is_open_while_the_tool_runs(
    call, tool_server, db_session
):
    open_during_call: list[bool] = []
    tool_server.during_call = lambda: open_during_call.append(
        db_session.in_transaction()
    )
    assert call().execution_status == "SUCCEEDED"
    assert open_during_call == [False]


def test_unguarded_connection_is_not_reused_once_the_address_check_applies(
    tool_server, monkeypatch
):
    real = socket.getaddrinfo
    answers = ["127.0.0.1"]

    def lookup(host, port, *args, **kwargs):
        if host != HOST:
            return real(host, port, *args, **kwargs)
        address = answers.pop(0) if len(answers) > 1 else answers[0]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    server = SimpleNamespace(
        id=uuid.uuid4(),
        server_key="s",
        status="ACTIVE",
        endpoint_reference=f"http://{HOST}:{tool_server.port}/invoke",
    )
    tool = SimpleNamespace(id=uuid.uuid4(), tool_key="t", mcp_server_id=server.id)
    rows = {"MCPServer": server, "ToolResource": tool}

    def query(model):
        found = SimpleNamespace(first=lambda: rows[model.__name__])
        return SimpleNamespace(filter=lambda *_args: found)

    adapter = mcp_adapter.MCPToolExecutionAdapter(
        SimpleNamespace(query=query, commit=lambda: None), adapter_mode="PRODUCTION"
    )
    monkeypatch.setattr(adapter, "_mask_result_payload", lambda body, *_args: body)
    action = SimpleNamespace(
        integration_id=server.id,
        tool_id=tool.id,
        target=None,
        parameters={},
        environment="TEST",
    )
    assert adapter.execute(action, SimpleNamespace()).success
    assert len(tool_server.cookies) == 1

    # Public when validated, internal when connecting: the idle connection must not help.
    monkeypatch.setattr(settings, "mcp_allow_private_hosts", False)
    answers[:] = [PUBLIC, "127.0.0.1"]
    result = adapter.execute(action, SimpleNamespace())
    assert result.success is False
    assert "internal address" in result.error_message
    assert len(tool_server.cookies) == 1


def test_receipt_is_settled_before_the_response_and_evidence_after(
    call, db_session, runtime_stack
):
    writer = DeferredWriter()
    release = threading.Event()
    correlation_id = f"corr-{uuid.uuid4().hex}"
    # Holds the lane of this identity until the assertions below have run.
    writer.submit(runtime_stack["identity"].id, lambda: release.wait(10))

    def trajectories():
        return (
            db_session.query(RuntimeTrajectory)
            .filter(RuntimeTrajectory.correlation_id == correlation_id)
            .all()
        )

    try:
        results = [
            call(deferred=writer, correlation_id=correlation_id) for _ in range(2)
        ]
        for result in results:
            receipt = RuntimeEnforcementRepository(db_session).get_receipt(
                result.receipt_id
            )
            assert receipt.execution_status == "SUCCEEDED"
        assert trajectories() == []
    finally:
        release.set()
    assert writer.drain(timeout=10)
    db_session.rollback()

    # Both receipts land in one trajectory, in order.
    (trajectory,) = trajectories()
    events = (
        db_session.query(EvidenceEvent)
        .filter(EvidenceEvent.trajectory_id == trajectory.id)
        .order_by(EvidenceEvent.sequence_number)
        .all()
    )
    assert [e.sequence_number for e in events] == list(range(1, len(events) + 1))
    assert [e.event_type for e in events].count("TOOL_EXECUTION_SUCCEEDED") == 2


def test_calls_of_one_session_are_projected_one_at_a_time(call, db_session):
    """They share a trajectory although each call has its own correlation id."""

    class Writer(DeferredWriter):
        keys: set = set()

        def submit(self, key, job):
            self.keys.add(key)
            super().submit(key, job)

    writer = Writer(workers=4)
    session_id = f"session-{uuid.uuid4().hex}"
    for number in range(4):
        call(
            deferred=writer,
            correlation_id=f"{session_id}-{number}",
            client_context={"session_id": session_id},
        )
    assert writer.drain(timeout=20)
    assert len(writer.keys) == 1
    db_session.rollback()

    (trajectory,) = (
        db_session.query(RuntimeTrajectory)
        .filter(RuntimeTrajectory.client_session_id == session_id)
        .all()
    )
    events = (
        db_session.query(EvidenceEvent)
        .filter(EvidenceEvent.trajectory_id == trajectory.id)
        .order_by(EvidenceEvent.sequence_number)
        .all()
    )
    assert [e.sequence_number for e in events] == list(range(1, len(events) + 1))
    assert [e.event_type for e in events].count("TOOL_EXECUTION_SUCCEEDED") == 4
