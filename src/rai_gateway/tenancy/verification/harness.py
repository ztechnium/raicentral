"""Run the full tenant isolation verification matrix (RAI-WP49)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from rai_gateway.tenancy.verification.domain import VerificationReport
from rai_gateway.tenancy.verification.fixtures import (
    SyntheticTenantPair,
    build_synthetic_tenant_pair,
)
from rai_gateway.tenancy.verification.migration_restore import probe_migration_restore
from rai_gateway.tenancy.verification.probes import (
    probe_cache,
    probe_credentials,
    probe_events,
    probe_export,
    probe_idor,
    probe_jobs,
    probe_sql,
)


@dataclass
class TenantIsolationHarness:
    """Coordinates defensive probes across isolation surfaces."""

    pair: SyntheticTenantPair

    @classmethod
    def with_synthetic_pair(cls) -> TenantIsolationHarness:
        return cls(pair=build_synthetic_tenant_pair())

    def run(self, db: Session) -> VerificationReport:
        results = [
            probe_idor(self.pair),
            probe_sql(db, self.pair),
            probe_jobs(self.pair),
            probe_events(db, self.pair),
            probe_cache(self.pair),
            probe_export(self.pair),
            probe_credentials(self.pair),
            probe_migration_restore(db, self.pair),
        ]
        return VerificationReport(
            results=results,
            notes=(
                "Defensive regression matrix with synthetic tenants and mocked "
                "integrations. Not a certification or penetration-test claim."
            ),
        )


def run_tenant_isolation_verification(db: Session) -> VerificationReport:
    return TenantIsolationHarness.with_synthetic_pair().run(db)
