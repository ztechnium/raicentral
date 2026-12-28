"""Check the address of an outbound connection at the moment it is opened.

Checking a host name before a request is not enough. The HTTP client looks the name up
again when it connects, and whoever controls its DNS can answer differently the second
time: a public address for the check, then ``127.0.0.1`` or the cloud metadata service for
the connection (DNS rebinding).

:func:`guard_connections` closes that gap. The client resolves a name once, every address is
checked, and the connection goes to one of those addresses. TLS still verifies the
certificate against the host name. Reused connections were checked when they were opened.

A proxy from the environment (``HTTPS_PROXY``) resolves names itself, so connections
through it are not covered here; the proxy has to refuse internal addresses.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from collections.abc import Callable, Iterable
from typing import Any

import anyio
import anyio.to_thread
import httpcore
import httpx

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class BlockedAddressError(httpx.ConnectError):
    """The host name resolved to an address that this client may not reach."""


def parse_address(address: str) -> IPAddress:
    """The address that is really reached: IPv4 wrapped in IPv6 is unwrapped."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip in _NAT64:
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip


def is_internal(ip: IPAddress) -> bool:
    """Loopback, private, link-local (cloud metadata) and other non-public addresses."""
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def resolve_addresses(host: str) -> list[str]:
    """Every address of ``host``, IPv4 first. Raises ``socket.gaierror``."""
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    addresses = dict.fromkeys(str(info[4][0]) for info in infos)
    return sorted(addresses, key=lambda address: ":" in address)


def _checked_addresses(host: str, blocked: Callable[[IPAddress], bool]) -> list[str]:
    try:
        addresses = resolve_addresses(host)
    except OSError as exc:
        raise httpcore.ConnectError(f"Cannot resolve {host}") from exc
    if not addresses:
        raise httpcore.ConnectError(f"No addresses for {host}")
    # One internal address is enough to refuse: an honest public host has none.
    if any(blocked(parse_address(address)) for address in addresses):
        raise BlockedAddressError(f"{host} resolves to an internal address")
    return addresses


class _Attempts:
    """Splits the connect timeout over the addresses, so a dead one leaves time."""

    def __init__(self, timeout: float | None) -> None:
        self._deadline = None if timeout is None else time.monotonic() + timeout

    def timeout(self, addresses_left: int) -> float | None:
        if self._deadline is None:
            return None
        return max(self._deadline - time.monotonic(), 0.001) / addresses_left


class _GuardedBackend(httpcore.NetworkBackend):
    def __init__(
        self, inner: httpcore.NetworkBackend, blocked: Callable[[IPAddress], bool]
    ) -> None:
        self._inner = inner
        self._blocked = blocked

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        attempts = _Attempts(timeout)
        addresses = _checked_addresses(host, self._blocked)
        for left in range(len(addresses), 0, -1):
            try:
                return self._inner.connect_tcp(
                    addresses[-left],
                    port,
                    timeout=attempts.timeout(left),
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if left == 1:
                    raise
        raise AssertionError("unreachable")

    def connect_unix_socket(self, *args: Any, **kwargs: Any) -> httpcore.NetworkStream:
        raise httpcore.ConnectError("Unix sockets are not allowed")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


class _AsyncGuardedBackend(httpcore.AsyncNetworkBackend):
    def __init__(
        self,
        inner: httpcore.AsyncNetworkBackend,
        blocked: Callable[[IPAddress], bool],
    ) -> None:
        self._inner = inner
        self._blocked = blocked

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        attempts = _Attempts(timeout)
        try:
            with anyio.fail_after(timeout):
                # A slow resolver must not stall the event loop.
                addresses = await anyio.to_thread.run_sync(
                    _checked_addresses, host, self._blocked, abandon_on_cancel=True
                )
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout(f"Resolving {host} timed out") from exc
        for left in range(len(addresses), 0, -1):
            try:
                return await self._inner.connect_tcp(
                    addresses[-left],
                    port,
                    timeout=attempts.timeout(left),
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if left == 1:
                    raise
        raise AssertionError("unreachable")

    async def connect_unix_socket(
        self, *args: Any, **kwargs: Any
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("Unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def guard_connections(
    client: httpx.Client | httpx.AsyncClient,
    blocked: Callable[[IPAddress], bool] = is_internal,
) -> None:
    """Make ``client`` refuse to connect to an address for which ``blocked`` is true.

    httpx has no public option for its network backend. If an upgrade moves these
    attributes this raises, so a client is never left unguarded without notice.
    """
    pool: Any = client._transport._pool  # type: ignore[union-attr]
    inner = pool._network_backend
    if isinstance(client, httpx.AsyncClient):
        pool._network_backend = _AsyncGuardedBackend(inner, blocked)
    else:
        pool._network_backend = _GuardedBackend(inner, blocked)
