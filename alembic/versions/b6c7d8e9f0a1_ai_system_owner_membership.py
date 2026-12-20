"""ai_system_owner_membership

Adds the per-system AI system owner to ai_system_accountabilities so that
AI_SYSTEM_OWNER members can be scoped to the systems they own.

Revision ID: b6c7d8e9f0a1
Revises: a5b6c7d8e9f0
Create Date: 2026-12-20 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b6c7d8e9f0a1"
down_revision: Union[str, None] = "a5b6c7d8e9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("ai_system_accountabilities") as batch:
        batch.add_column(
            sa.Column("ai_system_owner_membership_id", sa.UUID(), nullable=True)
        )
        batch.create_foreign_key(
            "fk_ai_system_accountability_ai_system_owner",
            "organization_memberships",
            ["ai_system_owner_membership_id"],
            ["id"],
        )


def downgrade() -> None:
    with op.batch_alter_table("ai_system_accountabilities") as batch:
        batch.drop_constraint(
            "fk_ai_system_accountability_ai_system_owner", type_="foreignkey"
        )
        batch.drop_column("ai_system_owner_membership_id")
