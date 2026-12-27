"""Deny-by-default route policy for profile-bound roles.

The governance API historically gated most routes on "has any active
membership", and several broad read permissions (``risk:read``,
``evidence:read``, ...) are org-wide. That is wrong for the roles whose data
access must be narrow: ``BUSINESS_OWNER`` (assigned systems only) and the
dashboard roles ``FINANCIAL_OFFICER``, ``INFORMATION_SECURITY_OFFICER`` and
``COMPLIANCE_OFFICER``.

A caller holding any of those roles may reach only the routes in ``ROUTE_RULES``
(everything else is 403), and each rule names the RBAC permission that some
role of the caller must grant. Scope is then decided *per operation*:

* if any role granting the permission is not an owner-scoped role, the caller
  has an explicit organization-wide grant for this operation;
* otherwise the operation is limited to the systems the caller's accountable
  memberships (business owner / AI system owner) are assigned to.

An unrelated role never widens an operation it does not grant. The decision is
stored on ``request.state.rai_route_scope`` and consumed by
``registry.ownership`` so existing handlers apply it before counting, listing
and paging.

Callers with none of these roles are only checked against
``LEGACY_ROUTE_RULES`` (governance, organization and portfolio routes).
Platform admins are never restricted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from fastapi import Request
from sqlalchemy.orm import Session

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.core.principal import Principal
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.models.governance import (
    AISystemAccountability,
    OrganizationMembership,
)

_BO = GovernanceRole.BUSINESS_OWNER.value
_AISO = GovernanceRole.AI_SYSTEM_OWNER.value

PROFILE_BOUND_ROLES: frozenset[str] = frozenset(
    {
        _BO,
        GovernanceRole.FINANCIAL_OFFICER.value,
        GovernanceRole.INFORMATION_SECURITY_OFFICER.value,
        GovernanceRole.COMPLIANCE_OFFICER.value,
    }
)
SCOPED_ROLES: frozenset[str] = frozenset({_BO, _AISO})

_UUID = r"[0-9a-fA-F-]{36}"


@dataclass(frozen=True)
class RouteRule:
    method: str
    pattern: re.Pattern[str]
    permission: Optional[str]  # None: no data, any profile role may call it


def _r(method: str, regex: str, permission: Optional[str]) -> RouteRule:
    return RouteRule(method, re.compile(f"^{regex}$"), permission)


# Every route a profile-bound role can reach. Anything else is denied.
ROUTE_RULES: tuple[RouteRule, ...] = (
    # Session / identity plumbing: no tenant data.
    _r("GET", r"/v1/auth/(me|context)", None),
    _r(
        "POST",
        r"/v1/auth/(logout|logout-all|refresh|change-password|verify-email|"
        r"resend-verification)",
        None,
    ),
    # Registry (handlers apply system scope).
    _r("GET", r"/v1/ai-systems", "registry:read"),
    _r("GET", rf"/v1/ai-systems/{_UUID}", "registry:read"),
    _r("GET", rf"/v1/ai-systems/{_UUID}/agents", "registry:read"),
    _r("GET", rf"/v1/ai-systems/{_UUID}/hierarchy", "registry:read"),
    _r("GET", rf"/v1/agents/{_UUID}", "registry:read"),
    _r("GET", rf"/v1/agents/{_UUID}/versions", "registry:read"),
    _r("GET", rf"/v1/agent-versions/{_UUID}", "registry:read"),
    # Approvals.
    _r("GET", r"/v1/approval-requests", "approvals:read"),
    _r("GET", rf"/v1/approval-requests/{_UUID}", "approvals:read"),
    _r("POST", rf"/v1/approval-requests/{_UUID}/(approve|reject)", "approvals:approve"),
    # Reports: aggregates need an owned ai_system_id for scoped callers;
    # conversations and snapshots are not reachable.
    _r(
        "GET",
        r"/v1/reports/(summary|risk|policies|budgets|runtime|assurance)",
        "reports:read",
    ),
    _r("GET", rf"/v1/reports/ai-systems/{_UUID}", "reports:read"),
    # Incidents (read only).
    _r("GET", r"/v1/incidents", "incident:read"),
    _r("GET", rf"/v1/incidents/{_UUID}", "incident:read"),
    _r("GET", rf"/v1/incidents/{_UUID}/history", "incident:read"),
    # Risk findings.
    _r("GET", r"/v1/risk/findings", "risk:read"),
    _r("GET", rf"/v1/risk/findings/{_UUID}", "risk:read"),
    # Governance reviews, exceptions, control assessments.
    _r("GET", r"/v1/governance-reviews", "governance_review:read"),
    _r("GET", rf"/v1/governance-reviews/{_UUID}", "governance_review:read"),
    _r("POST", rf"/v1/governance-reviews/{_UUID}/decide", "governance_review:decide"),
    _r("GET", r"/v1/governance-exceptions", "exception:read"),
    _r("GET", rf"/v1/governance-exceptions/{_UUID}", "exception:read"),
    _r("GET", r"/v1/control-frameworks", "control:read"),
    _r("GET", rf"/v1/ai-systems/{_UUID}/control-assessments", "control:read"),
    # FinOps (org-wide by design; granted only to roles with the permission).
    _r(
        "GET",
        r"/v1/finops/(summary|dashboard|costs|costs/timeseries|costs/breakdown|"
        r"timeseries|dimensions|breakdown|top-spenders|budgets|trajectories|"
        r"models|alerts|reconciliation)",
        "finops:read",
    ),
    _r("GET", rf"/v1/finops/trajectories/{_UUID}", "finops:read"),
    _r("GET", r"/v1/finops/export", "finops:export"),
    # Assigned-systems aggregates (scope derived inside the handler).
    _r("GET", r"/v1/dashboard/business/summary", "dashboard:business:read"),
    _r("GET", r"/v1/dashboard/owner/summary", "dashboard:owner:read"),
    _r("GET", r"/v1/dashboard/compliance/summary", "compliance:read"),
    # Security officer: sanitized projections only (never raw incident/risk rows).
    _r("GET", r"/v1/dashboard/security/[a-z-]+", "security:read"),
    # Facts about this build, no organization data.
    _r("GET", r"/v1/security/owasp-agentic", "security:read"),
)


# Operation-level permissions for the governance / organization / portfolio
# routes. These historically required only "has any active membership".
# Every caller (not only profile-bound roles) now needs a role that grants the
# named permission; the existing default grants keep legacy roles working.
_ORG = r"/v1/organization"
LEGACY_ROUTE_RULES: tuple[RouteRule, ...] = (
    _r("GET", rf"{_ORG}/governance-profile", "organization_governance:read"),
    _r("PATCH", rf"{_ORG}/governance-profile", "organization_governance:manage"),
    _r(
        "GET",
        rf"{_ORG}/(memberships|members|departments)",
        "organization_governance:read",
    ),
    _r("POST", rf"{_ORG}/(memberships|members/invite)", "organization:members:manage"),
    _r("POST", rf"{_ORG}/departments", "organization_governance:manage"),
    _r("PATCH", rf"{_ORG}/departments/{_UUID}", "organization_governance:manage"),
    _r("DELETE", rf"{_ORG}/departments/{_UUID}", "organization_governance:manage"),
    _r("PATCH", rf"{_ORG}/people/[^/]+/department", "organization:members:manage"),
    _r("PATCH", rf"{_ORG}/members/{_UUID}", "organization:members:manage"),
    _r(
        "DELETE",
        rf"{_ORG}/(members/{_UUID}|people/[^/]+)",
        "organization:members:manage",
    ),
    _r("POST", rf"{_ORG}/reset", "organization:reset"),
    _r("POST", rf"{_ORG}/seed-data", "organization:reset"),
    _r("GET", r"/v1/governance-reviews", "governance_review:read"),
    _r("POST", r"/v1/governance-reviews", "governance_review:read"),
    _r("GET", rf"/v1/governance-reviews/{_UUID}", "governance_review:read"),
    _r("POST", rf"/v1/governance-reviews/{_UUID}/decide", "governance_review:decide"),
    _r("POST", rf"/v1/governance-reviews/{_UUID}/assign", "governance_review:manage"),
    _r("GET", r"/v1/governance-attestations", "organization_governance:read"),
    _r("POST", r"/v1/governance-attestations", "organization_governance:read"),
    _r("GET", r"/v1/governance-exceptions", "exception:read"),
    _r("GET", rf"/v1/governance-exceptions/{_UUID}", "exception:read"),
    _r("POST", r"/v1/governance-exceptions", "exception:request"),
    _r(
        "POST",
        rf"/v1/governance-exceptions/{_UUID}/(approve|reject|revoke)",
        "exception:approve",
    ),
    _r("POST", r"/v1/governance-exceptions/expire", "exception:approve"),
    _r(
        "POST",
        r"/v1/governance/seed-reference-pilots",
        "organization_governance:manage",
    ),
    _r("GET", r"/v1/portfolio/export", "portfolio:report"),
    _r(
        "GET",
        r"/v1/portfolio/(reports|report-schedules|decisions)(/[^/]+)?",
        "portfolio:read",
    ),
    _r("POST", r"/v1/portfolio/reports", "portfolio:report"),
    _r("POST", r"/v1/portfolio/report-schedules", "portfolio:report_schedule"),
    _r("PATCH", r"/v1/portfolio/report-schedules/[^/]+", "portfolio:report_schedule"),
    _r("POST", r"/v1/portfolio/decisions", "portfolio:decision"),
    _r("POST", r"/v1/portfolio/projections/refresh", "portfolio:executive"),
    _r("GET", r"/v1/portfolio/[a-z-]+", "portfolio:read"),
)


def match_rule(
    method: str, path: str, rules: tuple[RouteRule, ...] = ROUTE_RULES
) -> Optional[RouteRule]:
    path = path.rstrip("/") or "/"
    for rule in rules:
        if rule.method == method and rule.pattern.match(path):
            return rule
    return None


def _active_memberships(
    db: Session, user_id: str, requested_tenant_id: Optional[str] = None
) -> list[OrganizationMembership]:
    """Valid active memberships in the tenant this request acts in."""
    from rai_gateway.core.authorization import _membership_currently_valid
    from rai_gateway.tenancy.service import resolve_tenant_for_memberships

    rows = (
        db.query(OrganizationMembership)
        .filter(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == MembershipStatus.ACTIVE.value,
        )
        .all()
    )
    active = [m for m in rows if _membership_currently_valid(m)]
    if not active:
        return []
    tenant = resolve_tenant_for_memberships(
        db, active, requested_tenant_id=requested_tenant_id
    )
    return [m for m in active if m.tenant_id is None or m.tenant_id == tenant.id]


def _role_permissions(db: Session, roles: set[str]) -> dict[str, frozenset[str]]:
    from rai_gateway.core.authorization import (
        TENANT_ROLE_TO_RBAC_ROLE,
        load_permissions_for_roles,
    )

    out: dict[str, frozenset[str]] = {}
    for role in roles:
        rbac = TENANT_ROLE_TO_RBAC_ROLE.get(role)
        out[role] = load_permissions_for_roles(db, [rbac]) if rbac else frozenset()
    return out


_ID_SEGMENT = re.compile(r"/(?:[0-9a-fA-F-]{36}|[0-9]+)(?=/|$)")


def sanitized_route(path: str) -> str:
    """Path with identifiers replaced, so the audit record carries no data ids."""
    return _ID_SEGMENT.sub("/{id}", path.rstrip("/") or "/")


def audit_denial(
    request: Request,
    principal: Principal,
    memberships: list[OrganizationMembership],
    *,
    permission: Optional[str],
    reason: str,
) -> None:
    """Emit a metadata-only audit record for a denied route.

    Never includes the query string, headers, body, email or object ids.
    """
    try:
        from rai_gateway.core import observability

        observability.log_admin_audit(
            trace_id=request.headers.get("X-Request-ID")
            or observability.generate_trace_id(),
            actor_user_id=principal.user_id,
            actor_role=",".join(sorted({m.role for m in memberships})) or "none",
            action="authz.route_denied",
            target={
                "method": request.method,
                "route": sanitized_route(request.url.path),
                "required_permission": permission,
            },
            reason=reason,
        )
    except Exception:  # auditing must never turn a denial into a 500
        pass


def _denied(permission: Optional[str] = None) -> RaiException:
    return RaiException(
        error_code=ErrorCode.NOT_ALLOWED,
        message="Not available for your role",
        details={"required_permission": permission} if permission else None,
    )


def decide_scope(
    db: Session, memberships: list[OrganizationMembership], permission: str
) -> tuple[bool, set | None]:
    """Operation-level scope: ``(allowed, systems)``; ``systems`` None = org-wide."""
    perms = _role_permissions(db, {m.role for m in memberships})
    granting = [
        m for m in memberships if permission in perms[m.role] or "*" in perms[m.role]
    ]
    if not granting:
        return False, None
    if any(m.role not in SCOPED_ROLES for m in granting):
        return True, None
    owner_ids = [m.id for m in granting if m.role == _AISO]
    business_ids = [m.id for m in granting if m.role == _BO]
    systems: set = set()
    if owner_ids:
        systems |= {
            r[0]
            for r in db.query(AISystemAccountability.ai_system_id)
            .filter(AISystemAccountability.ai_system_owner_membership_id.in_(owner_ids))
            .all()
        }
    if business_ids:
        systems |= {
            r[0]
            for r in db.query(AISystemAccountability.ai_system_id)
            .filter(
                AISystemAccountability.business_owner_membership_id.in_(business_ids)
            )
            .all()
        }
    return True, systems


def enforce_profile_route_policy(
    request: Request, db: Session, principal: Principal
) -> None:
    """Apply the deny-by-default policy; record the per-operation scope."""
    if principal.is_platform_admin():
        return
    memberships = _active_memberships(
        db, principal.user_id, request.headers.get("X-Tenant-ID")
    )
    if not memberships:
        return  # handlers reject callers without a membership
    if any(m.role in PROFILE_BOUND_ROLES for m in memberships):
        rule = match_rule(request.method, request.url.path)
        if rule is None:
            audit_denial(
                request,
                principal,
                memberships,
                permission=None,
                reason="route_not_allowed",
            )
            raise _denied()
    else:
        rule = match_rule(request.method, request.url.path, LEGACY_ROUTE_RULES)
        if rule is None:
            return
    if rule.permission is None:
        return
    allowed, systems = decide_scope(db, memberships, rule.permission)
    if not allowed:
        audit_denial(
            request,
            principal,
            memberships,
            permission=rule.permission,
            reason="permission_missing",
        )
        raise _denied(rule.permission)
    request.state.rai_route_scope = (principal.user_id, systems)
