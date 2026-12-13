"""OpenTelemetry bridge for trajectory / session correlation (RAI-WP28)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from opentelemetry import trace

from rai_gateway.core.observability import get_current_trace_id


def current_otel_trace_id() -> str | None:
    """Return the active OTEL trace id (32-hex) when a recording span exists."""
    return get_current_trace_id()


def annotate_session_span(
    *,
    trajectory_id: UUID | str | None = None,
    session_key: str | None = None,
    correlation_id: str | None = None,
    client_session_id: str | None = None,
    conversation_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Annotate the current span with session/trajectory attributes.

    Returns the attribute map applied (empty when no recording span). Safe no-op
    when OpenTelemetry is not configured or the span is not recording.
    """
    attrs: dict[str, Any] = {}
    if trajectory_id is not None:
        attrs["rai.trajectory_id"] = str(trajectory_id)
    if session_key:
        attrs["rai.session_key"] = str(session_key)
    if correlation_id:
        attrs["rai.correlation_id"] = str(correlation_id)
    if client_session_id:
        attrs["rai.client_session_id"] = str(client_session_id)
    if conversation_id:
        attrs["rai.conversation_id"] = str(conversation_id)
    if extra:
        for key, value in extra.items():
            if value is None:
                continue
            attrs[f"rai.{key}" if not str(key).startswith("rai.") else str(key)] = value

    span = trace.get_current_span()
    if span is not None and span.is_recording() and attrs:
        for key, value in attrs.items():
            span.set_attribute(key, value)
        return attrs
    return {}
