"""Material change detection between agent versions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.models.registry import (
    AgentVersion,
    AgentVersionDependency,
    MaterialChangeRecord,
    ToolResource,
)
from rai_gateway.registry.fingerprint import (
    build_snapshot,
    compute_fingerprint,
    fingerprint_snapshot,
)
from rai_gateway.registry.domain import (
    AgentVersionStatus,
    ChangeCategory,
    MaterialChangeStatus,
)


@dataclass
class DetectedChange:
    change_category: ChangeCategory
    change_description: str
    is_material: bool
    reason: str
    previous_value: str | None
    current_value: str | None


def _dependency_key(dep: AgentVersionDependency) -> str:
    return f"{dep.resource_type}:{dep.resource_id}"


def _load_tool_map(db: Session, tool_ids: set[UUID]) -> dict[UUID, ToolResource]:
    if not tool_ids:
        return {}
    rows = db.query(ToolResource).filter(ToolResource.id.in_(tool_ids)).all()
    return {row.id: row for row in rows}


def compare_versions(
    db: Session,
    from_version: AgentVersion | None,
    to_version: AgentVersion,
    from_deps: list[AgentVersionDependency],
    to_deps: list[AgentVersionDependency],
) -> list[DetectedChange]:
    """Compare two agent versions and return detected governance changes."""
    changes: list[DetectedChange] = []

    from_dep_map = {_dependency_key(d): d for d in from_deps}
    to_dep_map = {_dependency_key(d): d for d in to_deps}

    from_tool_ids = {d.resource_id for d in from_deps if d.resource_type == "tool"}
    to_tool_ids = {d.resource_id for d in to_deps if d.resource_type == "tool"}
    tool_map = _load_tool_map(db, from_tool_ids | to_tool_ids)

    # Added dependencies
    for key, dep in to_dep_map.items():
        if key in from_dep_map:
            continue
        category = _resource_type_to_category(dep.resource_type)
        is_material = _is_material_addition(dep, tool_map)
        reason = _material_reason(dep, tool_map, added=True)
        changes.append(
            DetectedChange(
                change_category=category,
                change_description=f"Added {dep.resource_type} {dep.resource_id}",
                is_material=is_material,
                reason=reason,
                previous_value=None,
                current_value=key,
            )
        )

    # Removed dependencies
    for key, dep in from_dep_map.items():
        if key in to_dep_map:
            continue
        category = _resource_type_to_category(dep.resource_type)
        changes.append(
            DetectedChange(
                change_category=category,
                change_description=f"Removed {dep.resource_type} {dep.resource_id}",
                is_material=True,
                reason="Removal of declared governance dependency",
                previous_value=key,
                current_value=None,
            )
        )

    # Modified capabilities on shared dependencies
    for key in set(from_dep_map) & set(to_dep_map):
        prev = from_dep_map[key]
        curr = to_dep_map[key]
        for fld, cat, why in (
            ("access_mode", ChangeCategory.PERMISSION, "Access mode changed"),
            ("usage_purpose", ChangeCategory.BUSINESS_PURPOSE, "Usage purpose changed"),
        ):
            before, after = (getattr(prev, fld) or None), (getattr(curr, fld) or None)
            if before != after:
                changes.append(
                    DetectedChange(
                        change_category=cat,
                        change_description=f"{fld} change on {key}",
                        is_material=True,
                        reason=why,
                        previous_value=before,
                        current_value=after,
                    )
                )
        if bool(prev.required if prev.required is not None else True) != bool(
            curr.required if curr.required is not None else True
        ):
            changes.append(
                DetectedChange(
                    change_category=ChangeCategory.CONFIGURATION,
                    change_description=f"Required flag change on {key}",
                    is_material=True,
                    reason="Dependency required flag changed",
                    previous_value=str(prev.required),
                    current_value=str(curr.required),
                )
            )
        if (prev.capability_declaration or None) != (
            curr.capability_declaration or None
        ):
            changes.append(
                DetectedChange(
                    change_category=ChangeCategory.PERMISSION,
                    change_description=f"Capability change on {key}",
                    is_material=True,
                    reason="Increased or changed permission/capability declaration",
                    previous_value=prev.capability_declaration,
                    current_value=curr.capability_declaration,
                )
            )

    # Risk tier change
    if from_version and (from_version.risk_tier or None) != (
        to_version.risk_tier or None
    ):
        changes.append(
            DetectedChange(
                change_category=ChangeCategory.RISK_TIER,
                change_description="Risk tier changed",
                is_material=True,
                reason="Risk tier change requires reassessment",
                previous_value=from_version.risk_tier,
                current_value=to_version.risk_tier,
            )
        )

    # Configuration digest change
    if from_version and (from_version.configuration_digest or None) != (
        to_version.configuration_digest or None
    ):
        changes.append(
            DetectedChange(
                change_category=ChangeCategory.CONFIGURATION,
                change_description="Configuration snapshot changed",
                is_material=True,
                reason="Governance-relevant configuration changed",
                previous_value=from_version.configuration_digest,
                current_value=to_version.configuration_digest,
            )
        )

    return changes


def _resource_type_to_category(resource_type: str) -> ChangeCategory:
    mapping = {
        "model": ChangeCategory.MODEL,
        "tool": ChangeCategory.TOOL,
        "mcp_server": ChangeCategory.MCP_SERVER,
        "external_service": ChangeCategory.EXTERNAL_SERVICE,
        "data_source": ChangeCategory.DATA_SOURCE,
    }
    return mapping.get(resource_type, ChangeCategory.CONFIGURATION)


def _is_material_addition(
    dep: AgentVersionDependency,
    tool_map: dict[UUID, ToolResource],
) -> bool:
    if dep.resource_type == "tool":
        tool = tool_map.get(dep.resource_id)
        if tool and tool.consequential_action:
            return True
    if dep.resource_type in ("mcp_server", "external_service", "data_source"):
        return True
    if dep.resource_type == "model":
        return True
    return False


def _material_reason(
    dep: AgentVersionDependency,
    tool_map: dict[UUID, ToolResource],
    *,
    added: bool,
) -> str:
    if dep.resource_type == "tool":
        tool = tool_map.get(dep.resource_id)
        if tool and tool.consequential_action:
            return f"New consequential tool: {tool.tool_key}"
        if tool:
            return f"New tool: {tool.tool_key}"
    action = "Added" if added else "Removed"
    return f"{action} {dep.resource_type} dependency"


def compute_configuration_digest(snapshot: dict[str, Any] | None) -> str | None:
    if not snapshot:
        return None
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class Baseline:
    """Explicit accepted comparison baseline (frozen snapshot, not live rows)."""

    version_id: UUID | None
    fingerprint: str | None
    snapshot: dict[str, Any] | None
    state: str  # PINNED | FIRST_VERSION | BASELINE_MISSING


def _materialize(
    snapshot: dict[str, Any],
) -> tuple[AgentVersion, list[AgentVersionDependency]]:
    """Transient (never session-added) objects rebuilt from a frozen snapshot."""
    frm = AgentVersion(
        configuration_digest=snapshot.get("configuration_digest"),
        risk_tier=snapshot.get("risk_tier"),
    )
    deps = [
        AgentVersionDependency(
            resource_type=d["resource_type"],
            resource_id=UUID(d["resource_id"]),
            usage_purpose=d.get("usage_purpose"),
            access_mode=d.get("access_mode"),
            capability_declaration=d.get("capability_declaration"),
            required=d.get("required", True),
        )
        for d in snapshot.get("dependencies", [])
    ]
    return frm, deps


def freeze_accepted_snapshot(db: Session, version: AgentVersion) -> None:
    """Called at approval: freeze what was accepted so later edits diff against it."""
    deps = _live_deps(db, version.id)
    snap = build_snapshot(version, deps)
    version.accepted_snapshot = snap
    version.accepted_fingerprint = fingerprint_snapshot(snap)


def _live_deps(db: Session, version_id: UUID) -> list[AgentVersionDependency]:
    return (
        db.query(AgentVersionDependency)
        .filter(AgentVersionDependency.agent_version_id == version_id)
        .all()
    )


def resolve_baseline(db: Session, version: AgentVersion) -> Baseline:
    """Baseline selection (never an intervening draft):

    1. The version's own frozen accepted snapshot (reopened approved version).
    2. A previously pinned baseline that still has a frozen snapshot.
    3. The latest lower-numbered version with a frozen accepted snapshot.
    4. Otherwise FIRST_VERSION / BASELINE_MISSING.
    """
    if version.baseline_reason and version.baseline_version_id:
        pinned = (
            db.query(AgentVersion)
            .filter(AgentVersion.id == version.baseline_version_id)
            .first()
        )
        if pinned is not None and pinned.accepted_snapshot:
            return Baseline(
                pinned.id,
                pinned.accepted_fingerprint,
                pinned.accepted_snapshot,
                "PINNED",
            )
    if version.accepted_snapshot:
        return Baseline(
            version.id,
            version.accepted_fingerprint,
            version.accepted_snapshot,
            "PINNED",
        )
    candidate = None
    if version.baseline_version_id:
        candidate = (
            db.query(AgentVersion)
            .filter(AgentVersion.id == version.baseline_version_id)
            .first()
        )
        if candidate is not None and not candidate.accepted_snapshot:
            candidate = None
    if candidate is None:
        candidate = (
            db.query(AgentVersion)
            .filter(
                AgentVersion.agent_id == version.agent_id,
                AgentVersion.version_number < version.version_number,
                AgentVersion.accepted_snapshot.isnot(None),
            )
            .order_by(AgentVersion.version_number.desc())
            .first()
        )
    if candidate is not None:
        return Baseline(
            candidate.id,
            candidate.accepted_fingerprint,
            candidate.accepted_snapshot,
            "PINNED",
        )
    # Legacy approvals pre-date frozen snapshots: use the latest APPROVED lower
    # version's live rows, flagged LEGACY_LIVE (never a draft).
    legacy = (
        db.query(AgentVersion)
        .filter(
            AgentVersion.agent_id == version.agent_id,
            AgentVersion.version_number < version.version_number,
            AgentVersion.lifecycle_status == AgentVersionStatus.APPROVED.value,
        )
        .order_by(AgentVersion.version_number.desc())
        .first()
    )
    if legacy is not None:
        snap = build_snapshot(legacy, _live_deps(db, legacy.id))
        return Baseline(legacy.id, fingerprint_snapshot(snap), snap, "LEGACY_LIVE")
    state = "FIRST_VERSION" if version.version_number <= 1 else "BASELINE_MISSING"
    return Baseline(None, None, None, state)


def _comparison_key(baseline_fp: str | None, target_fp: str) -> str:
    return hashlib.sha256(f"{baseline_fp or 'none'}|{target_fp}".encode()).hexdigest()


def apply_material_change_analysis(
    db: Session,
    to_version: AgentVersion,
    baseline: Baseline | None = None,
) -> list[DetectedChange]:
    """Compare against the accepted baseline and persist a comparison revision.

    Identical repeated comparisons are no-ops (no duplicate rows or triggers).
    Superseded comparisons are kept as history, never deleted.
    """
    from datetime import datetime, timezone

    baseline = baseline or resolve_baseline(db, to_version)
    to_deps = _live_deps(db, to_version.id)
    target_fp = compute_fingerprint(to_version, to_deps)
    to_version.governance_fingerprint = target_fp
    to_version.baseline_version_id = baseline.version_id
    to_version.baseline_fingerprint = baseline.fingerprint
    to_version.baseline_state = baseline.state

    from_version, from_deps = (None, [])
    if baseline.snapshot:
        from_version, from_deps = _materialize(baseline.snapshot)
    changes = compare_versions(db, from_version, to_version, from_deps, to_deps)
    key = _comparison_key(baseline.fingerprint, target_fp)

    active = (
        db.query(MaterialChangeRecord)
        .filter(
            MaterialChangeRecord.to_version_id == to_version.id,
            MaterialChangeRecord.superseded_at.is_(None),
        )
        .all()
    )
    if changes and active and all(r.comparison_key == key for r in active):
        if any(c.is_material for c in changes):
            # nothing new to record, but evidence granted for another configuration
            # since the last analysis must still not stand
            _invalidate_stale_assurance(db, to_version, target_fp)
        return changes  # identical comparison already recorded

    now = datetime.now(timezone.utc)
    for row in active:
        row.superseded_at = now

    affected = sorted({c.change_category.value for c in changes if c.is_material})
    for change in changes:
        db.add(
            MaterialChangeRecord(
                from_version_id=baseline.version_id,
                to_version_id=to_version.id,
                change_category=change.change_category.value,
                change_description=change.change_description,
                is_material=change.is_material,
                reason=change.reason,
                previous_value=change.previous_value,
                current_value=change.current_value,
                comparison_key=key,
                baseline_fingerprint=baseline.fingerprint,
                target_fingerprint=target_fp,
                affected_categories=affected,
                source="registry.material_change",
            )
        )

    has_material = any(c.is_material for c in changes)
    if has_material and baseline.snapshot:
        to_version.material_change_status = MaterialChangeStatus.MATERIAL.value
        if to_version.lifecycle_status == AgentVersionStatus.DRAFT.value:
            to_version.lifecycle_status = AgentVersionStatus.REASSESSMENT_REQUIRED.value
        # WP7: material change requires selective reevaluation; never reuse prior assurance
        _notify_wp7_material_change(db, to_version, changes, key, target_fp)
    elif changes:
        to_version.material_change_status = MaterialChangeStatus.NON_MATERIAL.value
    else:
        to_version.material_change_status = MaterialChangeStatus.NONE.value

    return changes


def _notify_wp7_material_change(
    db: Session,
    to_version: AgentVersion,
    changes: list[DetectedChange],
    comparison_key: str | None = None,
    target_fingerprint: str | None = None,
) -> None:
    """Create or update the open reassessment trigger for a material change."""
    try:
        from rai_gateway.evaluations.domain import (
            IMPACT_MAP,
            ReassessmentStatus,
            ReassessmentTriggerType,
        )
        from rai_gateway.models.evaluations import ReassessmentTrigger
        from rai_gateway.models.registry import Agent

        agent = db.query(Agent).filter(Agent.id == to_version.agent_id).first()
        if agent is None:
            return
        categories = sorted({c.change_category.value for c in changes if c.is_material})
        from rai_gateway.evaluations.domain import impacted_categories

        impacted: set[str] = impacted_categories(categories)
        # Map change categories to trigger types
        trigger_type = ReassessmentTriggerType.MANUAL.value
        if "MODEL" in categories:
            trigger_type = ReassessmentTriggerType.MODEL_CHANGED.value
        elif (
            "TOOL" in categories
            or "MCP_SERVER" in categories
            or "EXTERNAL_SERVICE" in categories
        ):
            trigger_type = ReassessmentTriggerType.TOOL_MCP_CHANGED.value
        elif "DATA_SOURCE" in categories:
            trigger_type = ReassessmentTriggerType.DATA_SOURCE_CHANGED.value
        elif "CONFIGURATION" in categories:
            trigger_type = ReassessmentTriggerType.SYSTEM_PROMPT_CHANGED.value

        open_trigger = (
            db.query(ReassessmentTrigger)
            .filter(
                ReassessmentTrigger.agent_version_id == to_version.id,
                ReassessmentTrigger.change_category.isnot(None),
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
            # Escalation/revision of the same episode: update, do not duplicate.
            if open_trigger.source_ref == comparison_key:
                _invalidate_stale_assurance(db, to_version, target_fingerprint)
                return
            open_trigger.change_category = ",".join(categories)
            open_trigger.impacted_categories = sorted(impacted) if impacted else None
            open_trigger.source_ref = comparison_key
            open_trigger.trigger_type = trigger_type
            open_trigger.dedupe_key = (
                open_trigger.dedupe_key or f"MATERIAL:{to_version.id}"
            )
            _invalidate_stale_assurance(db, to_version, target_fingerprint)
            return
        db.add(
            ReassessmentTrigger(
                ai_system_id=agent.ai_system_id,
                agent_version_id=to_version.id,
                trigger_type=trigger_type,
                change_category=",".join(categories),
                impacted_categories=sorted(impacted) if impacted else None,
                status=ReassessmentStatus.REQUIRED.value,
                reason="Material change detected; selective reevaluation required",
                source_ref=comparison_key,
                source_type="MATERIAL_CHANGE",
                dedupe_key=f"MATERIAL:{to_version.id}",
                blocking=True,
                created_by="system",
            )
        )
        # RAI-WP32: invalidate premature assurance for the affected fingerprint only
        _invalidate_stale_assurance(db, to_version, target_fingerprint)
    except Exception:
        # Do not break WP1 material-change path if WP7 tables are absent mid-migration
        pass


def _invalidate_stale_assurance(
    db: Session, to_version: AgentVersion, target_fingerprint: str | None
) -> None:
    """Invalidate VALID/CONDITIONAL assurance that is not bound to the version's
    current governance fingerprint (unbound legacy evidence is treated as affected).
    Assurance bound to the exact current fingerprint is never touched."""
    try:
        from datetime import datetime, timezone

        from rai_gateway.evaluations.domain import AssuranceStatus
        from rai_gateway.models.evaluations import AssuranceRecord

        now = datetime.now(timezone.utc)
        rows = (
            db.query(AssuranceRecord)
            .filter(
                AssuranceRecord.agent_version_id == to_version.id,
                AssuranceRecord.status.in_(
                    [AssuranceStatus.VALID.value, AssuranceStatus.CONDITIONAL.value]
                ),
                AssuranceRecord.superseded_at.is_(None),
            )
            .all()
        )
        for row in rows:
            if (
                target_fingerprint
                and row.governance_fingerprint
                and row.governance_fingerprint == target_fingerprint
            ):
                continue
            row.status = AssuranceStatus.INVALIDATED.value
            row.superseded_at = now
            row.reason = (
                "Material change detected; prior gate evidence is not transferable"
            )
    except Exception:  # noqa: BLE001 - assurance tables may be absent mid-migration
        pass
