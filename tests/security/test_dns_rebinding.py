"""DNS rebinding: a name that is public when checked and internal when connecting.

Each test runs a real server on loopback and asserts that the client never reaches it.
"""

from __future__ import annotations

import socket
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import httpx
import pytest

from rai_gateway.core.config import settings
from rai_gateway.runtime_enforcement.adapters.mcp import close_clients

HOST = "rebind.example.com"
PUBLIC = "93.184.216.34"


@pytest.fixture()
def internal_server(monkeypatch):
    """An HTTP server on 127.0.0.1 that records what reaches it."""
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            hits.append(self.headers["Host"])
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args):
            pass

    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    # The MCP client is shared and may exist already, with other proxy settings.
    close_clients()
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(
        url=f"http://{HOST}:{server.server_port}/v1/chat",
        port=server.server_port,
        hits=hits,
    )
    close_clients()
    server.shutdown()
    server.server_close()


@pytest.fixture()
def dns(monkeypatch):
    """Answers for HOST, one list of addresses per lookup; the last one repeats."""
    real = socket.getaddrinfo
    answers: list[list[str]] = []

    def lookup(host, port, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host  # asyncio encodes it
        if name != HOST:
            return real(host, port, *args, **kwargs)
        addresses = answers.pop(0) if len(answers) > 1 else answers[0]
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (address, port or 0),
            )
            for address in addresses
        ]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return answers


@pytest.fixture()
def gateway(monkeypatch):
    monkeypatch.setattr(settings, "provider_gateway_outbound_allowlist", HOST)
    monkeypatch.setattr(settings, "mcp_allow_http", True)
    monkeypatch.setattr(settings, "mcp_allow_private_hosts", False)


async def _gateway_call(url):
    from rai_gateway.provider_gateway.production.upstream_guard import (
        validate_upstream_url,
    )
    from rai_gateway.provider_gateway.transport import UpstreamTransport

    transport = UpstreamTransport(max_retries=0)
    try:
        return await transport.send("POST", validate_upstream_url(url).url, {}, b"{}")
    finally:
        await transport.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "internal", ["127.0.0.1", "::ffff:127.0.0.1", "169.254.169.254", "fd00:ec2::254"]
)
async def test_gateway_refuses_a_name_that_turns_internal(
    internal_server, dns, gateway, internal
):
    from rai_gateway.provider_gateway.errors import ProviderGatewayError

    dns[:] = [[PUBLIC], [internal]]
    with pytest.raises(ProviderGatewayError) as caught:
        await _gateway_call(internal_server.url)
    assert caught.value.code == "UPSTREAM_DNS_REBIND"
    assert internal_server.hits == []


@pytest.mark.asyncio
async def test_gateway_accepts_changed_public_addresses(dns, gateway, monkeypatch):
    """Providers rotate their addresses; only where they point to matters."""
    from rai_gateway.core import connection_guard
    from rai_gateway.provider_gateway.production.upstream_guard import address_blocked

    dns[:] = [["1.1.1.1"], ["8.8.8.8"]]
    for expected in ("1.1.1.1", "8.8.8.8"):
        assert connection_guard._checked_addresses(HOST, address_blocked) == [expected]


@pytest.mark.asyncio
async def test_private_hosts_stay_reachable_when_allowed_but_metadata_does_not(
    internal_server, dns, gateway, monkeypatch
):
    from rai_gateway.provider_gateway.errors import ProviderGatewayError

    monkeypatch.setattr(settings, "mcp_allow_private_hosts", True)
    dns[:] = [["127.0.0.1"]]
    result = await _gateway_call(internal_server.url)
    assert result.status_code == 200
    # Connected by address, but the server still sees the host name.
    assert internal_server.hits == [f"{HOST}:{internal_server.port}"]

    dns[:] = [["169.254.169.254"]]
    with pytest.raises(ProviderGatewayError) as caught:
        await _gateway_call(internal_server.url)
    assert caught.value.code == "UPSTREAM_HOST_DENIED"


def test_mcp_tool_call_refuses_a_name_that_turns_internal(
    internal_server, dns, monkeypatch
):
    from rai_gateway.runtime_enforcement.adapters import mcp

    monkeypatch.setattr(settings, "mcp_allow_http", True)
    monkeypatch.setattr(settings, "mcp_allow_private_hosts", False)
    server = SimpleNamespace(
        id=uuid.uuid4(),
        server_key="s",
        status="ACTIVE",
        endpoint_reference=internal_server.url,
    )
    tool = SimpleNamespace(id=uuid.uuid4(), tool_key="t", mcp_server_id=server.id)
    adapter, action = _mcp_adapter(mcp, server, tool)
    dns[:] = [[PUBLIC], ["127.0.0.1"]]
    result = adapter.execute(action, SimpleNamespace())
    assert result.success is False
    assert "internal address" in result.error_message
    assert internal_server.hits == []


def _mcp_adapter(mcp, server, tool):
    class Query:
        def __init__(self, row):
            self.row = row

        def filter(self, *_args):
            return self

        def first(self):
            return self.row

    rows = {"MCPServer": server, "ToolResource": tool}
    db = SimpleNamespace(
        query=lambda model: Query(rows[model.__name__]), commit=lambda: None
    )
    action = SimpleNamespace(
        integration_id=server.id,
        tool_id=tool.id,
        target=None,
        parameters={},
        environment="TEST",
    )
    return mcp.MCPToolExecutionAdapter(db, adapter_mode=mcp.PRODUCTION), action


def test_webhook_refuses_a_name_that_turns_internal(
    internal_server, dns, monkeypatch, db_session
):
    from rai_gateway.models.productization import WebhookDelivery
    from rai_gateway.sdk.webhooks import WebhookService

    monkeypatch.setattr(settings, "webhook_allow_http", True)
    monkeypatch.setattr(settings, "webhook_allow_private_hosts", False)
    dns[:] = [[PUBLIC]]
    service = WebhookService(db_session)
    endpoint, _secret = service.create_endpoint(
        name="rebind",
        url=internal_server.url,
        event_types=["test.rebind"],
        created_by="test",
    )
    (delivery_id,) = service.enqueue(event_type="test.rebind", payload={"a": 1})
    delivery = db_session.get(WebhookDelivery, delivery_id)
    dns[:] = [[PUBLIC], ["127.0.0.1"]]
    service._attempt_delivery(delivery)
    assert delivery.status != "DELIVERED"
    assert "internal address" in delivery.last_error
    assert internal_server.hits == []
    db_session.rollback()


def test_connects_to_the_next_address_when_one_is_down(internal_server, dns):
    from rai_gateway.core.connection_guard import guard_connections

    dns[:] = [["127.0.0.2", "127.0.0.1"]]
    with httpx.Client(timeout=5) as client:
        guard_connections(client, blocked=lambda _ip: False)
        assert client.post(internal_server.url).status_code == 200


def test_certificate_is_checked_against_the_name_not_the_address(dns):
    """The guard connects by address; TLS must still be told the host name."""
    from rai_gateway.core.connection_guard import guard_connections

    dns[:] = [["127.0.0.1"]]
    listener = socket.create_server(("127.0.0.1", 0))
    hello: list[bytes] = []

    def accept():
        connection, _ = listener.accept()
        hello.append(connection.recv(4096))
        connection.close()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    with httpx.Client(timeout=5, trust_env=False) as client:
        guard_connections(client, blocked=lambda _ip: False)
        with pytest.raises(httpx.ConnectError):
            client.get(f"https://{HOST}:{listener.getsockname()[1]}/")
    thread.join(5)
    listener.close()
    assert HOST.encode() in hello[0]  # SNI
