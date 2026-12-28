"""Shared-resource governance-change detection.

A catalog resource (model, tool, MCP server, data source, external service) is shared
by many agent versions. When a *governance-relevant* attribute of it changes, every
non-retired version that declares it as a dependency needs review - even though the
version's own configuration did not change. This opens (or updates in place) one
blocking reassessment trigger per affected version, deduplicated per
(resource, version). It never approves, clears or edits anything and only records
field *names* (never values) as evidence, so no secret/PII reaches the trigger.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# resource_type -> (change category for impact mapping, governance-relevant fields)
GOVERNANCE_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "model": (
        "MODEL",
        (
            "provider",
            "model_name",
            "model_version",
            "deployment_reference",
            "hosting_type",
        ),
    ),
    "tool": (
        "TOOL",
        (
            "provider",
            "sensitivity",
            "consequential_action",
            "status",
            "category",
            "capability_type",
            "side_effect",
            "default_risk",
            "default_requires_approval",
        ),
    ),
    "mcp_server": (
        "MCP_SERVER",
        ("provider", "environment", "endpoint_reference", "trust_classification"),
    ),
    "data_source": (
        "DATA_SOURCE",
        (
            "classification",
            "contains_personal_data",
            "contains_sensitive_data",
            "jurisdiction",
            "status",
            "owner",
        ),
    ),
    "external_service": (
        "EXTERNAL_SERVICE",
        ("provider", "status", "trust_classification", "data_sensitivity"),
    ),
}
_INACTIVE = frozenset({"RETIRED", "ARCHIVED", "REJECTED"})


def snapshot_resource(resource_type: str, resource: Any) -> dict[str, Any]:
    """Governance-field values of a resource right now (tool metadata flattened)."""
    _, fields = GOVERNANCE_FIELDS[resource_type]
    meta = dict(getattr(resource, "metadata_", None) or {})
    return {
        f: getattr(resource, f, meta.get(f)) if hasattr(resource, f) else meta.get(f)
        for f in fields
    }


def changed_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return sorted(k for k in after if before.get(k) != after.get(k))


def flag_dependent_versions(
    db: Session,
    *,
    resource_type: str,
    resource_id: UUID,
    before: dict[str, Any],
    after: dict[str, Any],
    actor: str = "system",
) -> list[UUID]:
    """Open/update review triggers on versions depending on the changed resource.

    Returns ids of affected versions. Never raises into the catalog update path.
    """
    fields = changed_fields(before, after)
    if not fields or resource_type not in GOVERNANCE_FIELDS:
        return []
    try:
        from rai_gateway.evaluations.domain import (
            ReassessmentStatus,
            ReassessmentTriggerType,
            impacted_categories,
        )
        from rai_gateway.models.evaluations import ReassessmentTrigger
        from rai_gateway.models.registry import (
            Agent,
            AgentVersion,
            AgentVersionDependency,
        )

        category = GOVERNANCE_FIELDS[resource_type][0]
        impacted = sorted(impacted_categories([category]))
        episode = hashlib.sha256(
            json.dumps(
                {"f": fields, "a": {k: str(after.get(k)) for k in fields}},
                sort_keys=True,
            ).encode()
        ).hexdigest()[:16]
        rows = (
            db.query(AgentVersion, Agent.ai_system_id)
            .join(
                AgentVersionDependency,
                AgentVersionDependency.agent_version_id == AgentVersion.id,
            )
            .join(Agent, Agent.id == AgentVersion.agent_id)
            .filter(
                AgentVersionDependency.resource_type == resource_type,
                AgentVersionDependency.resource_id == resource_id,
            )
            .all()
        )
        affected: list[UUID] = []
        for version, system_id in rows:
            if version.lifecycle_status in _INACTIVE or version.id in affected:
                continue
            affected.append(version.id)
            dedupe = f"RESOURCE:{resource_type}:{resource_id}:{version.id}"
            reason = f"Shared {resource_type} governance attribute(s) changed: {', '.join(fields)}"
            evidence = [f"resource:{resource_type}:{resource_id}", f"change:{episode}"]
            open_trigger = (
                db.query(ReassessmentTrigger)
                .filter(
                    ReassessmentTrigger.dedupe_key == dedupe,
                    ReassessmentTrigger.status.in_(
                        [
                            ReassessmentStatus.REQUIRED.value,
                            ReassessmentStatus.IN_PROGRESS.value,
                        ]
                    ),
                )
                .first()
            )
            if open_trigger is not None:
                # same open episode: refresh in place, never duplicate
                open_trigger.reason = reason
                open_trigger.evidence_refs = evidence
                open_trigger.source_ref = episode
                continue
            db.add(
                ReassessmentTrigger(
                    ai_system_id=system_id,
                    agent_version_id=version.id,
                    trigger_type=ReassessmentTriggerType.SHARED_RESOURCE_CHANGED.value,
                    change_category=category,
                    impacted_categories=impacted or None,
                    status=ReassessmentStatus.REQUIRED.value,
                    reason=reason,
                    source_ref=episode,
                    source_type="SHARED_RESOURCE",
                    dedupe_key=dedupe,
                    evidence_refs=evidence,
                    blocking=True,
                    created_by=actor,
                )
            )
        if affected:
            db.flush()
        return affected
    except Exception:  # noqa: BLE001 - detection must never break the catalog update
        logger.exception(
            "shared-resource change detection failed for %s %s",
            resource_type,
            resource_id,
        )
        return []
