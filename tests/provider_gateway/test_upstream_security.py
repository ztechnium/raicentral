"""Adversarial upstream destination tests (PR-E)."""

from __future__ import annotations

import pytest

from rai_gateway.core.config import settings
from rai_gateway.provider_gateway.errors import ProviderGatewayError
from rai_gateway.provider_gateway.production import upstream_guard
from rai_gateway.provider_gateway.production.upstream_guard import (
    validate_upstream_url,
)


def test_blocks_cloud_metadata_host() -> None:
    with pytest.raises(ProviderGatewayError) as exc:
        validate_upstream_url("https://metadata.google.internal/computeMetadata/v1/")
    assert exc.value.code == "UPSTREAM_HOST_DENIED"


def test_blocks_disallowed_host() -> None:
    with pytest.raises(ProviderGatewayError) as exc:
        validate_upstream_url("https://evil.example.com/v1/chat")
    assert exc.value.code == "UPSTREAM_HOST_DENIED"


def _resolve_to(monkeypatch, *addresses: str) -> None:
    monkeypatch.setattr(
        upstream_guard, "resolve_addresses", lambda _host: list(addresses)
    )


def test_private_endpoint_needs_private_hosts_allowed(monkeypatch) -> None:
    host = "myaccount.privatelink.azure.com"
    url = f"https://{host}/openai/deployments/x/chat/completions"
    monkeypatch.setattr(settings, "provider_gateway_outbound_allowlist", host)
    _resolve_to(monkeypatch, "10.20.30.40")
    with pytest.raises(ProviderGatewayError) as exc:
        validate_upstream_url(url)
    assert exc.value.code == "UPSTREAM_HOST_DENIED"
    monkeypatch.setattr(settings, "mcp_allow_private_hosts", True)
    assert validate_upstream_url(url).hostname == host


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "::1",
        "fd12::1",
        "fe80::1",
        "::ffff:10.0.0.1",
        "64:ff9b::a9fe:a9fe",  # 169.254.169.254 through NAT64
    ],
)
def test_internal_addresses_are_blocked(monkeypatch, address) -> None:
    # One internal address among public ones is enough.
    _resolve_to(monkeypatch, "8.8.8.8", address)
    with pytest.raises(ProviderGatewayError) as exc:
        validate_upstream_url("https://api.openai.com/v1/chat/completions")
    assert exc.value.code == "UPSTREAM_HOST_DENIED"


def test_public_addresses_are_allowed(monkeypatch) -> None:
    _resolve_to(monkeypatch, "8.8.8.8", "2606:4700::1111", "64:ff9b::808:808")
    validate_upstream_url("https://api.openai.com/v1/chat/completions")
