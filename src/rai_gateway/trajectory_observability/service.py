"""Façade for trajectory / session observability (RAI-WP28)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.evidence.audit_search import (
    AuditSearchFilters,
    AuditSearchService,
    default_audit_window,
)
from rai_gateway.trajectory_observability.correlator import SessionTraceCorrelator
from rai_gateway.trajectory_observability.domain import CorrelationQuery
from rai_gateway.trajectory_observability.export import ObservabilityExportService
from rai_gateway.trajectory_observability.otel_bridge import (
    annotate_session_span,
    current_otel_trace_id,
)


class TrajectoryObservabilityService:
    def __init__(self, db: Session) -> None:
        self._db = db
        self._correlator = SessionTraceCorrelator(db)
        self._audit = AuditSearchService(db)
        self._export = ObservabilityExportService(db)

    def resolve(self, query: CorrelationQuery, *, limit: int = 50) -> dict[str, Any]:
        matches = self._correlator.resolve(query, limit=limit)
        for match in matches:
            annotate_session_span(
                trajectory_id=match.trajectory_id,
                session_key=match.session_key,
                correlation_id=match.correlation_id,
                client_session_id=match.client_session_id,
                conversation_id=match.conversation_id,
            )
        return {
            "items": [m.to_dict() for m in matches],
            "count": len(matches),
            "query": query.non_empty_keys(),
            "current_otel_trace_id": current_otel_trace_id(),
        }

    def search(
        self,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        otel_trace_id: str | None = None,
        correlation_id: str | None = None,
        trajectory_id: UUID | None = None,
        conversation_id: str | None = None,
        entity_types: tuple[str, ...] = (
            "ENFORCEMENT",
            "EXECUTION",
            "EVIDENCE_EVENT",
        ),
        cursor: str | None = None,
        limit: int = 50,
        content_search: str | None = None,
    ) -> dict[str, Any]:
        if date_from is None or date_to is None:
            default_from, default_to = default_audit_window()
            date_from = date_from or default_from
            date_to = date_to or default_to
        filters = AuditSearchFilters(
            date_from=date_from,
            date_to=date_to,
            entity_types=entity_types,  # type: ignore[arg-type]
            correlation_id=correlation_id,
            trace_id=otel_trace_id,
            trajectory_id=trajectory_id,
            conversation_id=conversation_id,
            content_search=content_search,
        )
        result = self._audit.search(filters=filters, cursor=cursor, limit=limit)
        result["observability"] = {
            "otel_trace_id": otel_trace_id,
            "correlation_id": correlation_id,
            "current_otel_trace_id": current_otel_trace_id(),
        }
        return result

    def export_trajectory(
        self,
        trajectory_id: UUID,
        *,
        content_export_allowed: bool,
        redaction_mode: str | None = None,
    ) -> dict[str, Any]:
        return self._export.export_trajectory(
            trajectory_id,
            content_export_allowed=content_export_allowed,
            redaction_mode=redaction_mode or "SECRETS_ONLY",
        )
