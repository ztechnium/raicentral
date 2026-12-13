"""Trajectory and session observability (RAI-WP28)."""

from rai_gateway.trajectory_observability.correlator import SessionTraceCorrelator
from rai_gateway.trajectory_observability.domain import (
    CorrelationMatch,
    CorrelationQuery,
    ExportRedactionMode,
    ObservabilityResolveKey,
)
from rai_gateway.trajectory_observability.export import ObservabilityExportService
from rai_gateway.trajectory_observability.otel_bridge import (
    annotate_session_span,
    current_otel_trace_id,
)
from rai_gateway.trajectory_observability.service import TrajectoryObservabilityService

__all__ = [
    "CorrelationMatch",
    "CorrelationQuery",
    "ExportRedactionMode",
    "ObservabilityExportService",
    "ObservabilityResolveKey",
    "SessionTraceCorrelator",
    "TrajectoryObservabilityService",
    "annotate_session_span",
    "current_otel_trace_id",
]
