"""Safe trajectory export with mandatory secret redaction (RAI-WP28)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.evidence.content_access import apply_export_content_permission
from rai_gateway.evidence.redaction import redact_secrets, sha256_digest
from rai_gateway.evidence.service import TrajectoryService
from rai_gateway.models.evidence import RuntimeTrajectory
from rai_gateway.trajectory_observability.domain import ExportRedactionMode
from rai_gateway.trajectory_observability.otel_bridge import annotate_session_span


class ObservabilityExportService:
    SCHEMA_VERSION = "wp28.observability.v1"

    def __init__(self, db: Session) -> None:
        self._db = db
        self._trajectories = TrajectoryService(db)

    def export_trajectory(
        self,
        trajectory: RuntimeTrajectory | UUID,
        *,
        content_export_allowed: bool,
        redaction_mode: str = ExportRedactionMode.SECRETS_ONLY.value,
    ) -> dict[str, Any]:
        if isinstance(trajectory, UUID):
            row = self._trajectories.get_trajectory(trajectory)
            if row is None:
                raise KeyError(f"trajectory not found: {trajectory}")
            trajectory = row

        base = self._trajectories.export_trajectory(trajectory)
        # Always secret-scrub nested structures before permission stripping.
        scrubbed = redact_secrets(base)
        if not isinstance(scrubbed, dict):
            scrubbed = {"trajectory_id": str(trajectory.id), "trajectory": {}}

        mode = str(redaction_mode or ExportRedactionMode.SECRETS_ONLY.value).upper()
        if mode == ExportRedactionMode.METADATA_ONLY.value:
            content_export_allowed = False

        gated = apply_export_content_permission(
            scrubbed, allowed=bool(content_export_allowed)
        )
        gated["schema_version"] = self.SCHEMA_VERSION
        gated["redaction"] = {
            "mode": (
                ExportRedactionMode.METADATA_ONLY.value
                if not content_export_allowed
                else ExportRedactionMode.SECRETS_ONLY.value
            ),
            "secrets_scrubbed": True,
            "content_access": gated.get("content_access"),
        }
        gated["export_digest"] = sha256_digest(
            {
                "trajectory_id": gated.get("trajectory_id"),
                "schema_version": gated["schema_version"],
                "redaction": gated["redaction"],
                "trajectory": gated.get("trajectory"),
            }
        )
        annotate_session_span(
            trajectory_id=trajectory.id,
            session_key=trajectory.session_key,
            correlation_id=trajectory.correlation_id,
            client_session_id=trajectory.client_session_id,
            conversation_id=trajectory.conversation_id,
            extra={"export_schema": self.SCHEMA_VERSION},
        )
        return gated
