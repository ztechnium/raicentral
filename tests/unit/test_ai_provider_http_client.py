"""Calls to the RAI_AI_* model share one HTTP client."""

from __future__ import annotations

import httpx
import pytest

from rai_gateway.core import ai_provider


def test_client_is_shared_between_calls():
    assert ai_provider._http_client() is ai_provider._http_client()


@pytest.mark.parametrize(
    "closed", [httpx.RemoteProtocolError("disconnected"), httpx.ReadError("reset")]
)
def test_connection_closed_while_idle_is_retried_once(monkeypatch, closed):
    calls = []

    def respond(request):
        calls.append(request)
        if len(calls) == 1:
            raise closed
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(ai_provider, "_http_client", lambda: client)
    assert ai_provider._post("https://ai.test/v1", content=b"{}").json() == {"ok": True}
    assert len(calls) == 2


def test_a_second_failure_is_reported(monkeypatch):
    def respond(_request):
        raise httpx.ReadError("reset")

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(ai_provider, "_http_client", lambda: client)
    with pytest.raises(httpx.ReadError):
        ai_provider._post("https://ai.test/v1", content=b"{}")
