"""semantic cache off by default; onboarding verification can be INCOMPLETE

* New gateway cache policies start with semantic caching off. Stored policies keep
  their value.
* A verification that could not run every check ends as ``INCOMPLETE``.
* Earlier versions recorded activation and verification as successful without doing
  them. Those plans are corrected: no control was enabled and no check was run.

Revision ID: c3d4e5f6a8b9
Revises: b2c3d4e5f6a8
Create Date: 2026-12-26 18:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a8b9"
down_revision: Union[str, None] = "b2c3d4e5f6a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHECK = "ck_onb_verification_plan_status"
_PLANS = "onboarding_verification_plans"


def _status_check(*statuses: str) -> None:
    op.drop_constraint(_CHECK, _PLANS, type_="check")
    allowed = ",".join(f"'{s}'" for s in statuses)
    op.create_check_constraint(_CHECK, _PLANS, f"status IN ({allowed})")


def upgrade() -> None:
    op.alter_column(
        "gateway_cache_policies", "semantic_enabled", server_default=sa.text("false")
    )
    _status_check(
        "PREPARED", "VERIFYING", "VERIFIED", "INCOMPLETE", "FAILED", "DISCARDED"
    )
    op.execute(
        "UPDATE onboarding_verification_plans SET status = 'INCOMPLETE' "
        "WHERE status = 'VERIFIED' AND id IN ("
        "SELECT a.plan_id FROM onboarding_verification_attempts a "
        "JOIN onboarding_verification_dispatches d ON d.attempt_id = a.id "
        "WHERE d.evidence->>'outcome' = 'STUB_PASSED')"
    )
    op.execute(
        "UPDATE onboarding_verification_attempts SET outcome = 'INCOMPLETE' "
        "WHERE id IN (SELECT attempt_id FROM onboarding_verification_dispatches "
        "WHERE evidence->>'outcome' = 'STUB_PASSED')"
    )
    op.execute(
        "UPDATE onboarding_verification_dispatches SET status = 'SKIPPED' "
        "WHERE evidence->>'outcome' = 'STUB_PASSED'"
    )
    op.execute(
        "UPDATE onboarding_activation_plans SET status = 'FAILED' "
        "WHERE status = 'ACTIVATED' AND id IN ("
        "SELECT r.activation_plan_id FROM onboarding_runs r "
        "JOIN background_jobs j ON j.id = r.job_id "
        "WHERE j.result->>'outcome' = 'STUB_ACTIVATED')"
    )


def downgrade() -> None:
    # The corrected plans stay corrected: their earlier status was never true.
    op.execute(
        "UPDATE onboarding_verification_plans SET status = 'FAILED' "
        "WHERE status = 'INCOMPLETE'"
    )
    _status_check("PREPARED", "VERIFYING", "VERIFIED", "FAILED", "DISCARDED")
    op.alter_column(
        "gateway_cache_policies", "semantic_enabled", server_default=sa.text("true")
    )
