"""SSRF protection and outbound destination allowlisting.

:func:`validate_upstream_url` refuses a bad destination early, with a clear error. The
decision that counts is made again when the connection opens: ``UpstreamTransport`` passes
:func:`address_blocked` to :mod:`rai_gateway.core.connection_guard`, so an address that
changed after validation (DNS rebinding) is refused too.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

from rai_gateway.core.config import settings
from rai_gateway.core.connection_guard import (
    IPAddress,
    parse_address,
    resolve_addresses,
)
from rai_gateway.network_enforcement.provider_destinations import classify_hostname
from rai_gateway.provider_gateway import errors

_DEFAULT_SUFFIX_ALLOWLIST = (
    "api.openai.com",
    "openai.azure.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "aiplatform.googleapis.com",
    "bedrock-runtime.",
    "amazonaws.com",
    "localhost",
    "127.0.0.1",
)

_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "169.254.169.254",
        "metadata.azure.com",
        "metadata.aws.internal",
    }
)

_PRIVATE_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::/127"),  # unspecified and loopback
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)
_METADATA_NETS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fd00:ec2::/32"),
)


@dataclass(frozen=True, slots=True)
class ValidatedUpstream:
    url: str
    hostname: str


def _configured_allowlist() -> tuple[str, ...]:
    raw = (settings.provider_gateway_outbound_allowlist or "").strip()
    extras = (settings.provider_gateway_private_endpoint_suffixes or "").strip()
    combined: list[str] = []
    if raw:
        combined.extend(h.strip().lower() for h in raw.split(",") if h.strip())
    if extras:
        combined.extend(h.strip().lower() for h in extras.split(",") if h.strip())
    if not combined:
        return _DEFAULT_SUFFIX_ALLOWLIST
    return tuple(combined)


def _host_allowed(hostname: str) -> bool:
    host = hostname.lower().rstrip(".")
    if host in _METADATA_HOSTS:
        return False
    catalog = classify_hostname(host)
    if catalog is not None:
        return True
    for entry in _configured_allowlist():
        if entry.startswith("*."):
            suffix = entry[2:]
            if host == suffix or host.endswith(f".{suffix}"):
                return True
        elif entry.endswith("."):
            if host.endswith(entry.rstrip(".")) or host == entry.rstrip("."):
                return True
        elif host == entry or host.endswith(f".{entry}"):
            return True
    return False


def address_blocked(ip: IPAddress) -> bool:
    """Addresses the gateway must not call. The metadata service is never allowed."""
    if any(ip in net for net in _METADATA_NETS):
        return True
    if settings.mcp_allow_private_hosts:
        return False
    return any(ip in net for net in _PRIVATE_NETS)


def _reject_blocked_addresses(hostname: str) -> None:
    try:
        addresses = resolve_addresses(hostname)
    except socket.gaierror:
        return  # behind a proxy only the proxy may be able to resolve it
    if any(address_blocked(parse_address(address)) for address in addresses):
        raise errors.ProviderGatewayError(
            403,
            "UPSTREAM_HOST_DENIED",
            "Upstream resolves to a private or metadata address",
        )


def validate_upstream_url(
    url: str, *, check_dns: bool = True
) -> ValidatedUpstream:
    """Validate a gateway-controlled upstream URL and optionally its DNS targets.

    ``check_dns=False`` is safe only when the caller's HTTP transport enforces
    :func:`address_blocked` at socket connection time (connection guard).
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"https", "http"}:
        raise errors.ProviderGatewayError(
            502,
            "UPSTREAM_URL_INVALID",
            "Upstream URL must use http or https",
        )
    if parsed.scheme == "http" and not settings.mcp_allow_http:
        raise errors.ProviderGatewayError(
            403,
            "UPSTREAM_HTTP_DENIED",
            "Plain HTTP upstream is disabled",
        )
    host = parsed.hostname
    if not host:
        raise errors.ProviderGatewayError(
            502, "UPSTREAM_URL_INVALID", "Upstream URL missing host"
        )
    if not _host_allowed(host):
        raise errors.ProviderGatewayError(
            403,
            "UPSTREAM_HOST_DENIED",
            f"Host '{host}' is not on the gateway outbound allowlist",
        )
    if check_dns:
        _reject_blocked_addresses(host)
    return ValidatedUpstream(url=url, hostname=host)


def assert_safe_upstream_url(url: str) -> str:
    """Validate gateway-controlled upstream URL before httpx issues a request."""
    return validate_upstream_url(url).url
