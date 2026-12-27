"""
Security Configuration API

Phase 21: Production Configuration Validation

Provides endpoints for checking security configuration status.
"""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import (
    require_permission,
    require_platform_permission,
)
from rai_gateway.core.database import get_db
from rai_gateway.core.principal import Principal
from rai_gateway.core.security_config import get_security_status
from rai_gateway.core.tenant_context import TenantContext

router = APIRouter(prefix="/v1/security", tags=["security"])


@router.get("/config-status")
def get_config_status(
    principal: Principal = Depends(require_platform_permission("platform:admin")),
) -> dict[str, Any]:
    """
    Get security configuration status.

    Platform admin only. Returns current security configuration
    with errors and warnings.

    **Errors** = Critical issues that should block production deployment
    **Warnings** = Suboptimal settings that should be reviewed
    """
    return get_security_status()


@router.get("/health")
def security_health() -> dict[str, Any]:
    """
    Public security health check.

    Returns minimal status without exposing configuration details.
    Useful for k8s/health monitoring.
    """
    from rai_gateway.core.config import settings
    from rai_gateway.core.security_config import validate_production_security

    errors, warnings = validate_production_security()

    # Only expose counts, not details
    return {
        "secure": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "environment": settings.environment,
        "ready": len(errors) == 0 or settings.environment != "production",
    }


@router.get("/owasp-agentic")
def owasp_agentic_mapping(
    _tenant: TenantContext = Depends(require_permission("security:read")),
) -> dict[str, Any]:
    """Which shipped controls relate to each OWASP Agentic Top 10 category.

    A status says the control exists in this build. It does not say the control is
    switched on or tested in this deployment, and it is not a certification.
    """
    from rai_gateway.owasp_agentic import build_owasp_agentic_mapping

    return build_owasp_agentic_mapping().to_dict()


@router.post("/policy-redteam/run")
def run_policy_redteam(
    _tenant: TenantContext = Depends(require_permission("policies:write")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Run the built-in attack cases against the message and handoff gates.

    The cases use fixed rules and made-up identities, so this checks the gates and
    not this organization's own policies. No tool runs, and the receipts are undone.
    """
    from rai_gateway.policy_redteam.service import SafePolicyRedTeamEnvironment

    savepoint = db.begin_nested()
    try:
        environment = SafePolicyRedTeamEnvironment(db)
        suites = [
            environment.run_message_baseline().to_dict(),
            environment.run_delegation_baseline().to_dict(),
        ]
    finally:
        savepoint.rollback()
    return {
        "passed": all(
            s["attack_success_count"] == 0 and s["decision_mismatch_count"] == 0
            for s in suites
        ),
        "suites": suites,
    }
