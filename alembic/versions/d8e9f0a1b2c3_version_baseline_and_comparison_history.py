"""version_baseline_and_comparison_history

Additive columns for governance fingerprint / accepted baseline provenance on
agent_versions and comparison history on material_change_records. No backfill
of fingerprints or baselines: legacy versions have no frozen accepted snapshot,
so their baseline is resolved lazily (and marked BASELINE_MISSING when unknown)
rather than inferred from unrelated timestamps.

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
Create Date: 2026-12-22 11:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d8e9f0a1b2c3"
down_revision: Union[str, None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VERSION_COLS = [
    sa.Column("governance_fingerprint", sa.String(), nullable=True),
    sa.Column("accepted_fingerprint", sa.String(), nullable=True),
    sa.Column("accepted_snapshot", sa.JSON(), nullable=True),
    sa.Column("baseline_version_id", sa.UUID(), nullable=True),
    sa.Column("baseline_fingerprint", sa.String(), nullable=True),
    sa.Column("baseline_state", sa.String(), nullable=True),
    sa.Column("baseline_reason", sa.Text(), nullable=True),
]
_CHANGE_COLS = [
    sa.Column("comparison_key", sa.String(), nullable=True),
    sa.Column("baseline_fingerprint", sa.String(), nullable=True),
    sa.Column("target_fingerprint", sa.String(), nullable=True),
    sa.Column("affected_categories", sa.JSON(), nullable=True),
    sa.Column("source", sa.String(), nullable=True),
    sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
]


def upgrade() -> None:
    with op.batch_alter_table("agent_versions") as batch:
        for col in _VERSION_COLS:
            batch.add_column(col.copy())
        batch.create_foreign_key(
            "fk_agent_versions_baseline_version",
            "agent_versions",
            ["baseline_version_id"],
            ["id"],
        )
    with op.batch_alter_table("material_change_records") as batch:
        for col in _CHANGE_COLS:
            batch.add_column(col.copy())
    op.create_index(
        "ix_material_change_records_comparison_key",
        "material_change_records",
        ["comparison_key"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_material_change_records_comparison_key",
        table_name="material_change_records",
    )
    with op.batch_alter_table("material_change_records") as batch:
        for col in reversed(_CHANGE_COLS):
            batch.drop_column(col.name)
    with op.batch_alter_table("agent_versions") as batch:
        batch.drop_constraint("fk_agent_versions_baseline_version", type_="foreignkey")
        for col in reversed(_VERSION_COLS):
            batch.drop_column(col.name)
