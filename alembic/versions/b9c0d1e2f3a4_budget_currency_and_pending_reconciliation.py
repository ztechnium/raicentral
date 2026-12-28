"""budget currency columns (additive, no guessed currency)

Revision ID: b9c0d1e2f3a4
Revises: d4e5f6a8b9c0
Create Date: 2026-12-23 10:00:00.000000

Adds currency_code / currency_state / currency_parameter_path to
runtime_budgets. Existing AMOUNT/COST rules are stamped LEGACY_UNSPECIFIED and
keep enforcing exactly as before; no currency is assumed and no history is
relabelled. Other metrics are stamped NOT_APPLICABLE.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b9c0d1e2f3a4"
down_revision: Union[str, None] = "d4e5f6a8b9c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "runtime_budgets", sa.Column("currency_code", sa.String(3), nullable=True)
    )
    op.add_column(
        "runtime_budgets", sa.Column("currency_state", sa.String(), nullable=True)
    )
    op.add_column(
        "runtime_budgets",
        sa.Column("currency_parameter_path", sa.String(), nullable=True),
    )
    op.execute(
        "UPDATE runtime_budgets SET currency_state = "
        "CASE WHEN metric IN ('AMOUNT','COST') THEN 'LEGACY_UNSPECIFIED' "
        "ELSE 'NOT_APPLICABLE' END"
    )


def downgrade() -> None:
    op.drop_column("runtime_budgets", "currency_parameter_path")
    op.drop_column("runtime_budgets", "currency_state")
    op.drop_column("runtime_budgets", "currency_code")
