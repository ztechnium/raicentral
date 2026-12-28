"""Configured, revisioned risk-review rules (replaces the code-constant thresholds).

Overrides are append-only rows (``RiskReviewRuleSet``): the effective rules for a
system are its latest revision, else the instance default, else built-in defaults.
Only the tunable review thresholds are configurable; safety invariants are not:

* an executed EMERGENCY_STOP always opens a review (it cannot be removed from
  ``intervention_effects``);
* ``max_attempts`` is operational, not organizational policy;
* nothing here can approve, clear a finding or alter an assessment - rules only
  decide *when to ask for review*.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rai_gateway.models.risk_intelligence import RiskReviewRuleSet
from rai_gateway.risk_intelligence.domain import SEVERITY_RANK

_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
_EFFECTS = {
    "SUSPEND_RUNTIME_IDENTITY",
    "SUSPEND_AGENT_VERSION",
    "EMERGENCY_STOP",
    "DENY",
    "CONSTRAIN",
    "REQUIRE_APPROVAL",
}
_MANDATORY_EFFECTS = {"EMERGENCY_STOP"}
CONFIGURABLE = (
    "level_crossing",
    "finding_min_severity",
    "repeat_min_severity",
    "repeat_threshold",
    "repeat_window_days",
    "intervention_effects",
)
_RETRIES = 20


class InvalidRulesError(ValueError):
    """Rejected rule override (unknown key, out-of-range value, safety invariant)."""


def validate_overrides(overrides: dict[str, Any]) -> dict[str, Any]:
    """Return normalized overrides or raise InvalidRulesError."""
    if not isinstance(overrides, dict) or not overrides:
        raise InvalidRulesError("rules must be a non-empty object")
    unknown = set(overrides) - set(CONFIGURABLE)
    if unknown:
        raise InvalidRulesError(
            f"unknown or non-configurable rule(s): {sorted(unknown)}"
        )
    out: dict[str, Any] = {}
    for key, value in overrides.items():
        if key == "level_crossing":
            levels = list(value) if isinstance(value, (list, tuple)) else None
            if not levels or not set(levels) <= _LEVELS:
                raise InvalidRulesError(
                    f"level_crossing must be a non-empty subset of {sorted(_LEVELS)}"
                )
            if "CRITICAL" not in levels:
                raise InvalidRulesError("level_crossing must include CRITICAL")
            out[key] = tuple(sorted(set(levels)))
        elif key in ("finding_min_severity", "repeat_min_severity"):
            if value not in SEVERITY_RANK or value == "INFO":
                raise InvalidRulesError(
                    f"{key} must be one of LOW, MEDIUM, HIGH, CRITICAL"
                )
            if (
                key == "finding_min_severity"
                and SEVERITY_RANK[value] > SEVERITY_RANK["CRITICAL"]
            ):
                raise InvalidRulesError("invalid finding_min_severity")
            out[key] = value
        elif key == "repeat_threshold":
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not 1 <= value <= 1000
            ):
                raise InvalidRulesError("repeat_threshold must be an integer 1..1000")
            out[key] = value
        elif key == "repeat_window_days":
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not 1 <= value <= 90
            ):
                raise InvalidRulesError("repeat_window_days must be an integer 1..90")
            out[key] = value
        elif key == "intervention_effects":
            effects = (
                set(value) if isinstance(value, (list, tuple, set, frozenset)) else None
            )
            if not effects or not effects <= _EFFECTS:
                raise InvalidRulesError(
                    f"intervention_effects must be a subset of {sorted(_EFFECTS)}"
                )
            if not _MANDATORY_EFFECTS <= effects:
                raise InvalidRulesError(
                    "intervention_effects must include EMERGENCY_STOP"
                )
            out[key] = frozenset(effects)
    return out


def _latest(db: Session, ai_system_id: UUID | None) -> RiskReviewRuleSet | None:
    q = db.query(RiskReviewRuleSet)
    q = (
        q.filter(RiskReviewRuleSet.ai_system_id.is_(None))
        if ai_system_id is None
        else q.filter(RiskReviewRuleSet.ai_system_id == ai_system_id)
    )
    return q.order_by(RiskReviewRuleSet.revision.desc()).first()


def effective_rules(db: Session, ai_system_id: UUID | None, base=None):
    """(ReviewRules, override_revision); revision 0 = built-in defaults."""
    from rai_gateway.risk_intelligence.review_bridge import ReviewRules

    base = base or ReviewRules()
    row = (
        (
            db.query(RiskReviewRuleSet)
            .filter(
                or_(
                    RiskReviewRuleSet.ai_system_id == ai_system_id,
                    RiskReviewRuleSet.ai_system_id.is_(None),
                )
            )
            .order_by(
                RiskReviewRuleSet.ai_system_id.is_(None).asc(),
                RiskReviewRuleSet.revision.desc(),
            )
            .first()
        )
        if ai_system_id is not None
        else _latest(db, None)
    )
    if row is None:
        return base, 0
    try:
        return replace(base, **validate_overrides(row.rules)), row.revision
    except InvalidRulesError:
        # A stored row that no longer validates must never loosen review: use defaults.
        return base, 0


def set_rules(
    db: Session,
    *,
    ai_system_id: UUID | None,
    overrides: dict[str, Any],
    reason: str,
    actor: str,
) -> RiskReviewRuleSet:
    """Append a validated revision (never edits history)."""
    if not (reason or "").strip():
        raise InvalidRulesError("A reason is required to change review rules")
    clean = validate_overrides(overrides)
    stored = {
        k: sorted(v) if isinstance(v, (tuple, frozenset, set)) else v
        for k, v in clean.items()
    }
    for attempt in range(_RETRIES):
        latest = _latest(db, ai_system_id)
        row = RiskReviewRuleSet(
            ai_system_id=ai_system_id,
            revision=(latest.revision if latest else 0) + 1,
            rules=stored,
            reason=reason,
            created_by=actor,
        )
        db.add(row)
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()  # concurrent change took the revision: re-read and append
            if attempt == _RETRIES - 1:
                raise
    db.refresh(row)
    return row
