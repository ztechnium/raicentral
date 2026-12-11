"""Pluggable SIEM delivery sinks (generic; vendor connectors are WP42)."""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol

import httpx

from rai_gateway.core.config import settings

logger = logging.getLogger(__name__)


class DeliverySink(Protocol):
    def deliver(self, envelope: dict[str, Any], *, signature: str, key_id: str) -> None:
        """Raise on failure so the outbox can retry."""


class LogSink:
    """Default sink: structured log only (always available)."""

    def deliver(self, envelope: dict[str, Any], *, signature: str, key_id: str) -> None:
        logger.info(
            "siem_export_delivered",
            extra={
                "event_id": envelope.get("event_id"),
                "event_type": envelope.get("event_type"),
                "schema_version": envelope.get("schema_version"),
                "key_id": key_id,
                "signature": signature[:16],
            },
        )


class HttpWebhookSink:
    """POST signed envelope JSON to ``settings.siem_endpoint`` when configured."""

    def __init__(self, endpoint: str | None = None, *, timeout: float = 10.0) -> None:
        self.endpoint = (endpoint or settings.siem_endpoint or "").strip() or None
        self.timeout = timeout

    def deliver(self, envelope: dict[str, Any], *, signature: str, key_id: str) -> None:
        if not self.endpoint:
            raise RuntimeError("SIEM endpoint is not configured")
        body = {
            "envelope": envelope,
            "signature": signature,
            "key_id": key_id,
            "algorithm": "HMAC-SHA256",
        }
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(
                self.endpoint,
                content=json.dumps(body, default=str),
                headers={
                    "Content-Type": "application/json",
                    "X-RaiCentral-Signature": signature,
                    "X-RaiCentral-Key-Id": key_id,
                },
            )
            response.raise_for_status()


def default_sink() -> DeliverySink:
    if (settings.siem_endpoint or "").strip():
        return HttpWebhookSink()
    return LogSink()
