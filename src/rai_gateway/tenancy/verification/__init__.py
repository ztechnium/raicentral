"""Tenant isolation verification harness (RAI-WP49).

Defensive regression probes with synthetic tenants and mocked integrations.
Does not perform live offensive testing or exploit development.
"""

from rai_gateway.tenancy.verification.domain import (
    IsolationSurface,
    IsolationVerdict,
    SurfaceResult,
    VerificationReport,
)
from rai_gateway.tenancy.verification.harness import (
    TenantIsolationHarness,
    run_tenant_isolation_verification,
)

__all__ = [
    "IsolationSurface",
    "IsolationVerdict",
    "SurfaceResult",
    "TenantIsolationHarness",
    "VerificationReport",
    "run_tenant_isolation_verification",
]
