"""Policy lifecycle / policy-as-code (RAI-WP54)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from rai_gateway.models.policy_engine import (
    ContentRule,
    PolicyRevision,
    ToolRule,
)
from rai_gateway.models.registry import AISystem
from rai_gateway.policy.domain import EFFECT_PRECEDENCE, PolicyEffect
from rai_gateway.policy.errors import (
    PolicyConflictError,
    PolicyNotFoundError,
    PolicyValidationError,
)
from rai_gateway.policy.service import PolicyCollectionService

BUNDLE_SCHEMA = "rai.policy_bundle.v1"
VALID_STATUSES = {
    "DRAFT",
    "PENDING_APPROVAL",
    "PUBLISHED",
    "REJECTED",
    "ARCHIVED",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PolicyLifecycleService:
    def __init__(self, db: Session) -> None:
        self._db = db
        self._policies = PolicyCollectionService(db)

    def _require_system(self, ai_system_id: UUID) -> AISystem:
        system = self._db.query(AISystem).filter(AISystem.id == ai_system_id).first()
        if not system:
            raise PolicyNotFoundError("AI system", str(ai_system_id))
        return system

    def _next_revision(self, ai_system_id: UUID) -> int:
        latest = (
            self._db.query(PolicyRevision)
            .filter(PolicyRevision.ai_system_id == ai_system_id)
            .order_by(PolicyRevision.revision.desc())
            .first()
        )
        return (latest.revision + 1) if latest else 1

    def _get_revision(self, ai_system_id: UUID, revision_id: UUID) -> PolicyRevision:
        row = (
            self._db.query(PolicyRevision)
            .filter(
                PolicyRevision.id == revision_id,
                PolicyRevision.ai_system_id == ai_system_id,
            )
            .first()
        )
        if not row:
            raise PolicyNotFoundError("Policy revision", str(revision_id))
        return row

    def build_bundle(self, ai_system_id: UUID) -> dict[str, Any]:
        self._require_system(ai_system_id)
        payload = self._policies.get_collection_detail(ai_system_id)
        return {
            "schema": BUNDLE_SCHEMA,
            "ai_system_id": str(ai_system_id),
            "policy_collection": payload.get("collection"),
            "content_rules": payload.get("content_rules") or [],
            "tool_rules": payload.get("tool_rules") or [],
            "exported_at": _utcnow().isoformat(),
        }

    def lint_bundle(self, bundle: dict[str, Any]) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        if not isinstance(bundle, dict):
            raise PolicyValidationError("bundle must be an object")
        schema = bundle.get("schema")
        if schema and schema != BUNDLE_SCHEMA:
            errors.append(
                {
                    "code": "SCHEMA",
                    "message": f"Unsupported schema {schema}; expected {BUNDLE_SCHEMA}",
                }
            )
        content_rules = bundle.get("content_rules") or []
        tool_rules = bundle.get("tool_rules") or []
        if not isinstance(content_rules, list) or not isinstance(tool_rules, list):
            raise PolicyValidationError("content_rules and tool_rules must be arrays")

        valid_effects = {e.value for e in PolicyEffect}
        for idx, rule in enumerate(content_rules):
            path = f"content_rules[{idx}]"
            if not isinstance(rule, dict):
                errors.append(
                    {"code": "TYPE", "path": path, "message": "must be object"}
                )
                continue
            if not str(rule.get("title") or "").strip():
                errors.append(
                    {"code": "TITLE", "path": path, "message": "title is required"}
                )
            effect = rule.get("effect")
            if effect not in valid_effects:
                errors.append(
                    {
                        "code": "EFFECT",
                        "path": path,
                        "message": f"invalid effect: {effect}",
                    }
                )
            if rule.get("enabled") is False:
                warnings.append(
                    {
                        "code": "DISABLED",
                        "path": path,
                        "message": "rule is disabled",
                    }
                )

        for idx, rule in enumerate(tool_rules):
            path = f"tool_rules[{idx}]"
            if not isinstance(rule, dict):
                errors.append(
                    {"code": "TYPE", "path": path, "message": "must be object"}
                )
                continue
            if not str(rule.get("title") or "").strip():
                errors.append(
                    {"code": "TITLE", "path": path, "message": "title is required"}
                )
            effect = rule.get("effect")
            if effect not in valid_effects:
                errors.append(
                    {
                        "code": "EFFECT",
                        "path": path,
                        "message": f"invalid effect: {effect}",
                    }
                )
            if not rule.get("tool_id"):
                errors.append(
                    {
                        "code": "TOOL_ID",
                        "path": path,
                        "message": "tool_id is required",
                    }
                )

        return {
            "schema": "rai.policy_lint.v1",
            "ok": len(errors) == 0,
            "error_count": len(errors),
            "warning_count": len(warnings),
            "errors": errors,
            "warnings": warnings,
        }

    def simulate(
        self,
        *,
        ai_system_id: UUID,
        tool_id: str | None = None,
        tool_name: str | None = None,
        revision_id: UUID | None = None,
        bundle: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Dry-run: pick highest-precedence matching enabled tool rule effect."""
        self._require_system(ai_system_id)
        if bundle is None and revision_id is not None:
            bundle = self._get_revision(ai_system_id, revision_id).bundle
        if bundle is None:
            bundle = self.build_bundle(ai_system_id)

        matches: list[dict[str, Any]] = []
        for rule in bundle.get("tool_rules") or []:
            if not isinstance(rule, dict) or not rule.get("enabled", True):
                continue
            rid = str(rule.get("tool_id") or "")
            title = str(rule.get("title") or "")
            if tool_id and rid and rid != str(tool_id):
                continue
            if tool_name and tool_name.lower() not in title.lower():
                # Soft match on title when tool_id not provided
                if tool_id:
                    pass
                elif tool_name.lower() not in title.lower():
                    continue
            if tool_id is None and tool_name is None:
                continue
            if tool_id and rid == str(tool_id):
                matches.append(rule)
            elif tool_name and tool_name.lower() in title.lower():
                matches.append(rule)

        if not matches:
            decision = "ALLOW"
            selected = None
        else:
            selected = max(
                matches,
                key=lambda r: EFFECT_PRECEDENCE.get(str(r.get("effect")), 0),
            )
            decision = str(selected.get("effect") or "ALLOW")

        return {
            "schema": "rai.policy_simulate.v1",
            "ai_system_id": str(ai_system_id),
            "mutates_live_rules": False,
            "input": {"tool_id": tool_id, "tool_name": tool_name},
            "decision": decision,
            "matched_rule": selected,
            "match_count": len(matches),
        }

    def snapshot(
        self,
        ai_system_id: UUID,
        *,
        actor: str,
        notes: str | None = None,
    ) -> dict[str, Any]:
        bundle = self.build_bundle(ai_system_id)
        lint = self.lint_bundle(bundle)
        row = PolicyRevision(
            id=uuid4(),
            ai_system_id=ai_system_id,
            revision=self._next_revision(ai_system_id),
            status="DRAFT",
            bundle=bundle,
            lint_report=lint,
            created_by=actor,
            notes=notes or "Snapshot of live policy collection",
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._serialize(row)

    def import_bundle(
        self,
        ai_system_id: UUID,
        *,
        actor: str,
        bundle: dict[str, Any],
        notes: str | None = None,
    ) -> dict[str, Any]:
        self._require_system(ai_system_id)
        lint = self.lint_bundle(bundle)
        if not lint["ok"]:
            raise PolicyValidationError(
                f"Import rejected: {lint['error_count']} lint error(s)"
            )
        normalized = {
            **bundle,
            "schema": BUNDLE_SCHEMA,
            "ai_system_id": str(ai_system_id),
            "imported_at": _utcnow().isoformat(),
        }
        row = PolicyRevision(
            id=uuid4(),
            ai_system_id=ai_system_id,
            revision=self._next_revision(ai_system_id),
            status="DRAFT",
            bundle=normalized,
            lint_report=lint,
            created_by=actor,
            notes=notes or "Imported policy-as-code bundle",
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._serialize(row)

    def export_revision(
        self, ai_system_id: UUID, revision_id: UUID | None = None
    ) -> dict[str, Any]:
        if revision_id is None:
            return self.build_bundle(ai_system_id)
        row = self._get_revision(ai_system_id, revision_id)
        return row.bundle

    def request_publish(
        self,
        ai_system_id: UUID,
        revision_id: UUID,
        *,
        actor: str,
        exception_id: UUID | None = None,
    ) -> dict[str, Any]:
        row = self._get_revision(ai_system_id, revision_id)
        if row.status != "DRAFT":
            raise PolicyConflictError(
                f"Only DRAFT revisions can request publish (status={row.status})"
            )
        lint = self.lint_bundle(row.bundle or {})
        row.lint_report = lint
        if not lint["ok"] and exception_id is None:
            raise PolicyValidationError(
                "Lint errors must be fixed or linked via exception_id before publish"
            )
        row.status = "PENDING_APPROVAL"
        row.exception_id = exception_id
        row.notes = (row.notes or "") + f"\nPublish requested by {actor}"
        self._db.commit()
        self._db.refresh(row)
        return self._serialize(row)

    def approve_publish(
        self,
        ai_system_id: UUID,
        revision_id: UUID,
        *,
        actor: str,
    ) -> dict[str, Any]:
        row = self._get_revision(ai_system_id, revision_id)
        if row.status != "PENDING_APPROVAL":
            raise PolicyConflictError(
                f"Only PENDING_APPROVAL revisions can be approved (status={row.status})"
            )
        self._apply_bundle(ai_system_id, row.bundle or {}, actor=actor)
        row.status = "PUBLISHED"
        row.approved_by = actor
        row.published_at = _utcnow()
        self._db.commit()
        self._db.refresh(row)
        return self._serialize(row)

    def reject_publish(
        self,
        ai_system_id: UUID,
        revision_id: UUID,
        *,
        actor: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        row = self._get_revision(ai_system_id, revision_id)
        if row.status != "PENDING_APPROVAL":
            raise PolicyConflictError(
                f"Only PENDING_APPROVAL revisions can be rejected (status={row.status})"
            )
        row.status = "REJECTED"
        row.notes = (row.notes or "") + f"\nRejected by {actor}: {reason or 'n/a'}"
        self._db.commit()
        self._db.refresh(row)
        return self._serialize(row)

    def list_history(
        self, ai_system_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        self._require_system(ai_system_id)
        rows = (
            self._db.query(PolicyRevision)
            .filter(PolicyRevision.ai_system_id == ai_system_id)
            .order_by(PolicyRevision.revision.desc())
            .offset(max(0, offset))
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return {
            "schema": "rai.policy_history.v1",
            "ai_system_id": str(ai_system_id),
            "count": len(rows),
            "items": [self._serialize(r, include_bundle=False) for r in rows],
        }

    def _apply_bundle(
        self, ai_system_id: UUID, bundle: dict[str, Any], *, actor: str
    ) -> None:
        """Apply imported content/tool rule enablement + effects onto live rules.

        Creates missing content rules; updates matching existing rules by id when present.
        Does not delete live rules (fail-safe).
        """
        collection = self._policies.get_or_create_collection(ai_system_id, actor=actor)
        existing_content = {
            str(r.id): r
            for r in self._db.query(ContentRule)
            .filter(ContentRule.policy_collection_id == collection.id)
            .all()
        }
        for raw in bundle.get("content_rules") or []:
            if not isinstance(raw, dict):
                continue
            rid = str(raw.get("id") or "")
            if rid in existing_content:
                rule = existing_content[rid]
                if raw.get("title"):
                    rule.title = str(raw["title"])
                if raw.get("content") is not None:
                    rule.content = str(raw["content"])
                if raw.get("effect"):
                    self._policies._validate_effect(str(raw["effect"]))
                    rule.effect = str(raw["effect"])
                if "enabled" in raw:
                    rule.enabled = bool(raw["enabled"])
                self._policies._bump_rule_version(rule)
            else:
                self._policies.create_content_rule(
                    ai_system_id,
                    title=str(raw.get("title") or "Imported content rule"),
                    content=str(raw.get("content") or ""),
                    effect=str(raw.get("effect") or PolicyEffect.MONITOR.value),
                    enabled=bool(raw.get("enabled", False)),
                    required_approver_role=raw.get("required_approver_role"),
                    actor=actor,
                )

        existing_tools = {
            str(r.id): r
            for r in self._db.query(ToolRule)
            .filter(ToolRule.policy_collection_id == collection.id)
            .all()
        }
        for raw in bundle.get("tool_rules") or []:
            if not isinstance(raw, dict):
                continue
            rid = str(raw.get("id") or "")
            if rid in existing_tools:
                rule = existing_tools[rid]
                if raw.get("title"):
                    rule.title = str(raw["title"])
                if raw.get("effect"):
                    self._policies._validate_effect(str(raw["effect"]))
                    rule.effect = str(raw["effect"])
                if "enabled" in raw:
                    rule.enabled = bool(raw["enabled"])

        self._db.flush()

    @staticmethod
    def _serialize(
        row: PolicyRevision, *, include_bundle: bool = True
    ) -> dict[str, Any]:
        data = {
            "id": str(row.id),
            "ai_system_id": str(row.ai_system_id),
            "revision": row.revision,
            "status": row.status,
            "lint_report": row.lint_report,
            "created_by": row.created_by,
            "approved_by": row.approved_by,
            "exception_id": str(row.exception_id) if row.exception_id else None,
            "notes": row.notes,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "published_at": row.published_at.isoformat() if row.published_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        if include_bundle:
            data["bundle"] = row.bundle
        return data
