"""Domain types for trajectory / session observability (RAI-WP28)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID


class ObservabilityResolveKey(StrEnum):
    OTEL_TRACE_ID = "otel_trace_id"
    CORRELATION_ID = "correlation_id"
    CLIENT_SESSION_ID = "client_session_id"
    SESSION_KEY = "session_key"
    TRAJECTORY_ID = "trajectory_id"


class ExportRedactionMode(StrEnum):
    """Export always secret-scrubs; content bodies gated separately."""

    SECRETS_ONLY = "SECRETS_ONLY"
    METADATA_ONLY = "METADATA_ONLY"


@dataclass(frozen=True)
class CorrelationQuery:
    otel_trace_id: str | None = None
    correlation_id: str | None = None
    client_session_id: str | None = None
    session_key: str | None = None
    trajectory_id: UUID | None = None

    def non_empty_keys(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self.otel_trace_id and str(self.otel_trace_id).strip():
            out[ObservabilityResolveKey.OTEL_TRACE_ID.value] = str(
                self.otel_trace_id
            ).strip()
        if self.correlation_id and str(self.correlation_id).strip():
            out[ObservabilityResolveKey.CORRELATION_ID.value] = str(
                self.correlation_id
            ).strip()
        if self.client_session_id and str(self.client_session_id).strip():
            out[ObservabilityResolveKey.CLIENT_SESSION_ID.value] = str(
                self.client_session_id
            ).strip()
        if self.session_key and str(self.session_key).strip():
            out[ObservabilityResolveKey.SESSION_KEY.value] = str(
                self.session_key
            ).strip()
        if self.trajectory_id is not None:
            out[ObservabilityResolveKey.TRAJECTORY_ID.value] = str(self.trajectory_id)
        return out


@dataclass
class CorrelationMatch:
    trajectory_id: UUID
    session_key: str
    correlation_id: str | None
    client_session_id: str | None
    conversation_id: str | None
    matched_by: list[str] = field(default_factory=list)
    otel_trace_ids: list[str] = field(default_factory=list)
    status: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "trajectory_id": str(self.trajectory_id),
            "session_key": self.session_key,
            "correlation_id": self.correlation_id,
            "client_session_id": self.client_session_id,
            "conversation_id": self.conversation_id,
            "matched_by": list(self.matched_by),
            "otel_trace_ids": list(self.otel_trace_ids),
            "status": self.status,
        }
