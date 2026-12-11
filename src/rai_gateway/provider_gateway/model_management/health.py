"""Provider health probes for WP18 (no secrets in results)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from rai_gateway.provider_gateway.model_management.domain import (
    HealthReport,
    HealthStatus,
)
from rai_gateway.provider_gateway.production.upstream_guard import validate_upstream_url

# Stable probe URLs for known providers. Tests inject a transport; production
# may leave probes disabled via empty map / UNAVAILABLE when URL fails allowlist.
DEFAULT_PROBE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1/models",
    "anthropic": "https://api.anthropic.com/v1/models",
    "google_ai": "https://generativelanguage.googleapis.com/v1beta/models",
}


ProbeTransportFactory = Callable[[], httpx.BaseTransport]


def probe_provider(
    provider: str,
    *,
    probe_urls: dict[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    timeout_seconds: float = 3.0,
) -> HealthReport:
    """HTTP reachability probe. Never attaches credentials."""
    key = provider.strip().lower()
    urls = probe_urls if probe_urls is not None else DEFAULT_PROBE_URLS
    url = urls.get(key)
    if not url:
        return HealthReport(
            provider=key,
            status=HealthStatus.UNAVAILABLE,
            detail="No probe URL configured for provider",
        )
    try:
        validated = validate_upstream_url(url)
        target = validated.url
    except Exception as exc:  # fail closed on SSRF / allowlist miss
        return HealthReport(
            provider=key,
            status=HealthStatus.UNAVAILABLE,
            detail=f"Probe blocked by outbound policy: {exc}",
        )

    client_kwargs: dict[str, Any] = {"timeout": timeout_seconds}
    if transport is not None:
        client_kwargs["transport"] = transport
    try:
        with httpx.Client(**client_kwargs) as client:
            response = client.get(target)
        if 200 <= response.status_code < 500:
            # 401/403 still means the endpoint is reachable without using our secrets.
            status = HealthStatus.HEALTHY
            detail = f"Reachable (HTTP {response.status_code})"
        else:
            status = HealthStatus.UNHEALTHY
            detail = f"Upstream HTTP {response.status_code}"
        return HealthReport(provider=key, status=status, detail=detail)
    except httpx.TimeoutException:
        return HealthReport(
            provider=key,
            status=HealthStatus.UNHEALTHY,
            detail="Probe timed out",
        )
    except Exception as exc:
        return HealthReport(
            provider=key,
            status=HealthStatus.UNHEALTHY,
            detail=f"Probe failed: {type(exc).__name__}",
        )
