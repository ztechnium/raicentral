"""The enforcement controls onboarding can activate and verify (Step 07).

A control is looked up by kind and id, always inside the AI system it governs. Its
digest covers everything that decides what it enforces, so a control that somebody
edits after review is detected instead of being switched on unseen.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from rai_gateway.models.policy_engine import ContentRule, PolicyCollection, ToolRule
from rai_gateway.models.risk_intelligence import RuntimeBudget
from rai_gateway.onboarding.service import canonical_digest_obj
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository

CONTENT_RULE = "content_rule"
TOOL_RULE = "tool_rule"
RUNTIME_BUDGET = "runtime_budget"

# Key in the saved runtime selection -> control kind.
SELECTION_KEYS = {
    "content_rule_ids": CONTENT_RULE,
    "tool_rule_ids": TOOL_RULE,
    "budget_ids": RUNTIME_BUDGET,
}

_MODELS: dict[str, Any] = {
    CONTENT_RULE: ContentRule,
    TOOL_RULE: ToolRule,
    RUNTIME_BUDGET: RuntimeBudget,
}


@dataclass(frozen=True)
class Control:
    kind: str
    row: Any
    ai_system_id: uuid.UUID | None

    @property
    def title(self) -> str:
        return self.row.name if self.kind == RUNTIME_BUDGET else self.row.title

    @property
    def effect(self) -> str:
        if self.kind == RUNTIME_BUDGET:
            return self.row.effect_on_exceed
        return self.row.effect

    def digest(self) -> str:
        return canonical_digest_obj(
            {
                "kind": self.kind,
                "ai_system_id": str(self.ai_system_id),
                "title": self.title,
                "effect": self.effect,
                **_definition(self.kind, self.row),
            }
        )


def _definition(kind: str, row: Any) -> dict[str, Any]:
    if kind == CONTENT_RULE:
        return {
            "content": row.content,
            "applies_to": row.applies_to,
            "rule_version": row.rule_version,
            "evaluation_type": row.evaluation_type,
            "intervention_points": row.intervention_points,
            "failure_mode": row.failure_mode,
            "minimum_confidence": row.minimum_confidence,
            "remediation_type": row.remediation_type,
            "remediation_config": row.remediation_config,
            "approver": row.required_approver_role,
        }
    if kind == TOOL_RULE:
        return {
            "tool_id": str(row.tool_id),
            "mcp_server_id": str(row.mcp_server_id) if row.mcp_server_id else None,
            "match_mode": row.match_mode,
            "approver": row.required_approver_role,
            "conditions": sorted(
                (
                    [
                        c.sort_order,
                        c.parameter_path,
                        c.operator,
                        c.value_type,
                        c.value_json,
                    ]
                    for c in row.conditions or []
                ),
                key=lambda c: (c[0], c[1], c[2]),
            ),
        }
    return {
        "scope_type": row.scope_type,
        "scope_id": row.scope_id,
        "metric": row.metric,
        "tool_name": row.tool_name,
        "tool_id": str(row.tool_id) if row.tool_id else None,
        "resource_filter": row.resource_filter,
        "limit_value": row.limit_value,
        "window_seconds": row.window_seconds,
        "amount_parameter_path": row.amount_parameter_path,
        "enforcement_mode": row.enforcement_mode,
    }


def load_control(
    db: Session, kind: str, control_id: uuid.UUID, *, lock: bool = False
) -> Control | None:
    """The live control, or None when it was deleted or archived."""
    model = _MODELS.get(kind)
    if model is None:
        return None
    query = db.query(model).filter(model.id == control_id).populate_existing()
    if lock:
        query = query.with_for_update()
    row = query.one_or_none()
    if row is None or getattr(row, "archived_at", None) is not None:
        return None
    if kind == RUNTIME_BUDGET:
        return Control(kind, row, row.ai_system_id)
    collection = db.get(PolicyCollection, row.policy_collection_id)
    return Control(kind, row, collection.ai_system_id if collection else None)


def content_evaluator_ready(db: Session, ai_system_id: uuid.UUID | None) -> bool:
    """Content rules only take effect while an evaluator is configured and enabled."""
    config = RiskIntelligenceRepository(db).get_evaluator_config(ai_system_id)
    return bool(config and config.enabled)


def activation_warnings(db: Session, control: Control) -> list[str]:
    """What the reviewer should know before switching this control on."""
    row = control.row
    if control.kind == CONTENT_RULE:
        if not content_evaluator_ready(db, control.ai_system_id):
            return [
                "No content evaluator is configured for this system, so this rule "
                "will not be enforced until one is."
            ]
        return []
    if control.kind == TOOL_RULE:
        if not row.conditions:
            return ["Applies to every call of this tool."]
        return []
    unmeasured = row.metric in ("TOKEN_USAGE", "COST") or (
        row.metric == "AMOUNT" and not row.amount_parameter_path
    )
    if unmeasured and row.enforcement_mode == "MANDATORY":
        return [
            f"Calls that do not report {row.metric} will be denied while this "
            "budget is on."
        ]
    return []
