"""guardrail_configurations and audit sealing markers

* ``guardrail_configurations``: per-organization / per-system settings for the built-in
  guardrail templates. No rows are created, so every template starts OFF.
* ``*_sealed_at`` markers: which receipts and admin actions are already in the
  tamper-evident audit chain. NULL means "not sealed yet", so existing history is
  sealed by the runtime-events worker after the upgrade.

Revision ID: b2c3d4e5f6a8
Revises: a1b2c3d4e5f7
Create Date: 2026-12-26 12:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e5f6a8"
down_revision: Union[str, None] = "a1b2c3d4e5f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "guardrail_configurations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("template_key", sa.String(64), nullable=False),
        sa.Column("ai_system_id", sa.UUID(), sa.ForeignKey("ai_systems.id")),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.String(), nullable=False),
        sa.Column("created_at", _TS, server_default=sa.func.now()),
        sa.Column("updated_at", _TS, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_guardrail_configurations_ai_system_id",
        "guardrail_configurations",
        ["ai_system_id"],
    )
    op.create_index(
        "uq_guardrail_config_org",
        "guardrail_configurations",
        ["template_key"],
        unique=True,
        postgresql_where=sa.text("ai_system_id IS NULL"),
    )
    op.create_index(
        "uq_guardrail_config_system",
        "guardrail_configurations",
        ["template_key", "ai_system_id"],
        unique=True,
        postgresql_where=sa.text("ai_system_id IS NOT NULL"),
    )

    op.add_column("runtime_enforcement_receipts", sa.Column("decision_sealed_at", _TS))
    op.add_column("runtime_enforcement_receipts", sa.Column("execution_sealed_at", _TS))
    op.add_column("admin_audit", sa.Column("sealed_at", _TS))
    op.create_index(
        "ix_receipts_decision_unsealed",
        "runtime_enforcement_receipts",
        ["decision_finalized_at"],
        postgresql_where=sa.text(
            "decision_sealed_at IS NULL AND decision_finalized_at IS NOT NULL"
        ),
    )
    op.create_index(
        "ix_receipts_execution_unsealed",
        "runtime_enforcement_receipts",
        ["completed_at"],
        postgresql_where=sa.text(
            "execution_sealed_at IS NULL AND completed_at IS NOT NULL"
            " AND execution_attempted"
        ),
    )
    op.create_index(
        "ix_admin_audit_unsealed",
        "admin_audit",
        ["created_at"],
        postgresql_where=sa.text("sealed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_admin_audit_unsealed", table_name="admin_audit")
    op.drop_index(
        "ix_receipts_execution_unsealed", table_name="runtime_enforcement_receipts"
    )
    op.drop_index(
        "ix_receipts_decision_unsealed", table_name="runtime_enforcement_receipts"
    )
    op.drop_column("admin_audit", "sealed_at")
    op.drop_column("runtime_enforcement_receipts", "execution_sealed_at")
    op.drop_column("runtime_enforcement_receipts", "decision_sealed_at")
    op.drop_table("guardrail_configurations")
