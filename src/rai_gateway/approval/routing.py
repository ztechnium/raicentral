"""Authoritative approval routing from matched policy, risk, and fallback."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.approval.domain import ApprovalStageMode, ApprovalStageSpec
from rai_gateway.core.config import settings
from rai_gateway.models.governance import OrganizationGovernanceProfile
from rai_gateway.models.policy_engine import ToolRule
from rai_gateway.policy.domain import PolicyEffect

if TYPE_CHECKING:
    from rai_gateway.approval.requirement import RequirementResult


# Onboarding stores human labels such as "Finance". Financial Officer is a
# read-only FinOps role and cannot approve. Map finance labels onto the
# existing approval-capable business approver role.
_ROLE_LABEL_ALIASES = {
    "finance": "business_approver",
    "finance manager": "business_approver",
}


def normalize_approver_role(role: str | None) -> str | None:
    if not role:
        return None
    from rai_gateway.core.authorization import TENANT_ROLE_TO_RBAC_ROLE
    from rai_gateway.services.admin_console import _normalize_role

    mapped = TENANT_ROLE_TO_RBAC_ROLE.get(role, role)
    normalized = _normalize_role(mapped) or mapped
    alias_key = normalized.replace("_", " ")
    return _ROLE_LABEL_ALIASES.get(normalized) or _ROLE_LABEL_ALIASES.get(
        alias_key, normalized
    )


def approver_capable_roles() -> set[str]:
    from rai_gateway.services.admin_console import DEFAULT_RBAC_ROLES

    capable: set[str] = set()
    for role_id, data in DEFAULT_RBAC_ROLES.items():
        perms = set(data.get("permissions") or [])
        if "*" in perms or "approvals:approve" in perms:
            capable.add(role_id)
    return capable


def is_valid_approver_role(role: str | None) -> bool:
    normalized = normalize_approver_role(role)
    return bool(normalized) and normalized in approver_capable_roles()


@dataclass
class ApprovalRouting:
    """Resolved stage plan and audit snapshot for a new approval request."""

    required_roles: list[str] = field(default_factory=list)
    stages: list[ApprovalStageSpec] = field(default_factory=list)
    required_approver_role: str | None = None
    routing_source: str = "unresolved"
    routing_error: str | None = None
    matched_rule_ids: list[str] = field(default_factory=list)
    fallback_used: bool = False

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "required_roles": list(self.required_roles),
            "required_approver_role": self.required_approver_role,
            "routing_source": self.routing_source,
            "routing_error": self.routing_error,
            "matched_rule_ids": list(self.matched_rule_ids),
            "fallback_used": self.fallback_used,
            "stages": [stage.to_dict() for stage in self.stages],
            "approval_mode": "SINGLE_USE",
        }


def _unique_roles(roles: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for role in roles:
        normalized = normalize_approver_role(role)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(normalized)
    return ordered


def _stages_for_roles(roles: list[str]) -> list[ApprovalStageSpec]:
    if not roles:
        return []
    if len(roles) == 1:
        role = roles[0]
        return [
            ApprovalStageSpec(
                name=role.replace("_", " ").title(),
                mode=ApprovalStageMode.QUORUM.value,
                required_roles=[role],
                quorum_count=1,
            )
        ]
    return [
        ApprovalStageSpec(
            name=role.replace("_", " ").title(),
            mode=ApprovalStageMode.QUORUM.value,
            required_roles=[role],
            quorum_count=1,
        )
        for role in roles
    ]


def _roles_from_matched_rules(db: Session, matched_rule_ids: list[str]) -> list[str]:
    if not matched_rule_ids:
        return []
    ids: list[UUID] = []
    for raw in matched_rule_ids:
        try:
            ids.append(UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    if not ids:
        return []
    rules = (
        db.query(ToolRule)
        .filter(
            ToolRule.id.in_(ids),
            ToolRule.effect == PolicyEffect.REQUIRE_APPROVAL.value,
        )
        .all()
    )
    by_id = {str(rule.id): rule for rule in rules}
    roles: list[str] = []
    for rule_id in matched_rule_ids:
        rule = by_id.get(str(rule_id))
        if rule and rule.required_approver_role:
            roles.append(rule.required_approver_role)
    return roles


def _configured_fallback_role(db: Session) -> str | None:
    profile = (
        db.query(OrganizationGovernanceProfile)
        .filter(OrganizationGovernanceProfile.singleton_key == "default")
        .first()
    )
    if profile is not None and profile.approval_fallback_approver_role:
        return normalize_approver_role(profile.approval_fallback_approver_role)
    return normalize_approver_role(settings.approval_fallback_approver_role)


def resolve_approval_routing(
    db: Session,
    requirement: RequirementResult,
) -> ApprovalRouting:
    """Resolve the effective approver route. Never silently drop a matched role."""

    matched_ids = list(requirement.matched_rule_ids or [])
    if not matched_ids and requirement.policy_reference:
        matched_ids = [
            part.strip()
            for part in requirement.policy_reference.split(",")
            if part.strip()
        ]

    collected = _unique_roles(
        list(requirement.required_approver_roles or [])
        + (
            [requirement.required_approver_role]
            if requirement.required_approver_role
            else []
        )
        + _roles_from_matched_rules(db, matched_ids)
    )

    invalid = [role for role in collected if not is_valid_approver_role(role)]
    if invalid:
        return ApprovalRouting(
            required_roles=collected,
            required_approver_role=collected[0] if collected else None,
            routing_source="policy",
            routing_error=(
                "Configured approver role is missing or cannot approve: "
                + ", ".join(invalid)
            ),
            matched_rule_ids=matched_ids,
        )

    if collected:
        return ApprovalRouting(
            required_roles=collected,
            stages=_stages_for_roles(collected),
            required_approver_role=collected[0],
            routing_source="policy",
            matched_rule_ids=matched_ids,
        )

    fallback = _configured_fallback_role(db)
    if fallback and is_valid_approver_role(fallback):
        return ApprovalRouting(
            required_roles=[fallback],
            stages=_stages_for_roles([fallback]),
            required_approver_role=fallback,
            routing_source="fallback",
            matched_rule_ids=matched_ids,
            fallback_used=True,
        )

    return ApprovalRouting(
        routing_source="unresolved",
        routing_error=(
            "Approval is required but no approver role is configured. "
            "Set a policy required_approver_role or APPROVAL_FALLBACK_APPROVER_ROLE."
        ),
        matched_rule_ids=matched_ids,
    )


def stages_cover_required_roles(
    stages: list[ApprovalStageSpec] | list[dict[str, Any]],
    required_roles: list[str],
) -> bool:
    if not required_roles:
        return True
    covered: set[str] = set()
    for spec in stages:
        parsed = (
            spec
            if isinstance(spec, ApprovalStageSpec)
            else ApprovalStageSpec.from_dict(spec)
        )
        for role in parsed.required_roles:
            normalized = normalize_approver_role(role)
            if normalized:
                covered.add(normalized)
    needed = {normalize_approver_role(role) for role in required_roles}
    needed.discard(None)
    return needed.issubset(covered)
