"""Persist policy-driven approval routing on requests.

Revision ID: e9f0a1b2c3d4
Revises: c7d8e9f0a1b2
Create Date: 2026-12-22

Additive routing snapshot columns. Existing approval requests stay
SINGLE_USE and keep their historical status; no backfill of plans.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e9f0a1b2c3d4"
down_revision: Union[str, None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _add_column(table: str, column: sa.Column) -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if table not in set(inspector.get_table_names()):
        return
    existing = {c["name"] for c in inspector.get_columns(table)}
    if column.name not in existing:
        op.add_column(table, column)


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text()).with_variant(
        sa.JSON(), "sqlite"
    )
    _add_column(
        "approval_requests",
        sa.Column("required_approver_role", sa.String(), nullable=True),
    )
    _add_column(
        "approval_requests",
        sa.Column("routing_snapshot", json_type, nullable=True),
    )
    _add_column(
        "approval_requests",
        sa.Column("routing_error", sa.String(), nullable=True),
    )
    _add_column(
        "approval_requests",
        sa.Column("operation_id", sa.String(), nullable=True),
    )
    _add_column(
        "approval_requests",
        sa.Column(
            "approval_mode",
            sa.String(),
            nullable=False,
            server_default="SINGLE_USE",
        ),
    )
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if "approval_requests" in set(inspector.get_table_names()):
        indexes = {idx["name"] for idx in inspector.get_indexes("approval_requests")}
        if "ix_approval_requests_operation_id" not in indexes:
            op.create_index(
                "ix_approval_requests_operation_id",
                "approval_requests",
                ["operation_id"],
            )
    _add_column(
        "organization_governance_profiles",
        sa.Column("approval_fallback_approver_role", sa.String(), nullable=True),
    )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = set(inspector.get_table_names())
    if "organization_governance_profiles" in tables:
        existing = {
            c["name"] for c in inspector.get_columns("organization_governance_profiles")
        }
        if "approval_fallback_approver_role" in existing:
            op.drop_column(
                "organization_governance_profiles", "approval_fallback_approver_role"
            )
    if "approval_requests" not in tables:
        return
    indexes = {idx["name"] for idx in inspector.get_indexes("approval_requests")}
    if "ix_approval_requests_operation_id" in indexes:
        op.drop_index(
            "ix_approval_requests_operation_id", table_name="approval_requests"
        )
    existing = {c["name"] for c in inspector.get_columns("approval_requests")}
    for column in (
        "approval_mode",
        "operation_id",
        "routing_error",
        "routing_snapshot",
        "required_approver_role",
    ):
        if column in existing:
            op.drop_column("approval_requests", column)
