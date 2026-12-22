"""virtual keys BYOK tenant ownership

Revision ID: c7d8e9f0a1b2
Revises: b6c7d8e9f0a1
Create Date: 2026-12-22

Additive tenant_id / revoked_by columns for virtual keys and provider
credential refs/grants. Existing rows stay nullable for Community Edition
single-tenant compatibility. No destructive drops.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c7d8e9f0a1b2"
down_revision: Union[str, None] = "b6c7d8e9f0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _add_uuid_column(table: str, column: str) -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if table not in set(inspector.get_table_names()):
        return
    existing = {c["name"] for c in inspector.get_columns(table)}
    if column not in existing:
        op.add_column(
            table,
            sa.Column(column, postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_index(f"ix_{table}_{column}", table, [column])


def _add_string_column(table: str, column: str) -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if table not in set(inspector.get_table_names()):
        return
    existing = {c["name"] for c in inspector.get_columns(table)}
    if column not in existing:
        op.add_column(table, sa.Column(column, sa.String(), nullable=True))


def upgrade() -> None:
    _add_uuid_column("gateway_virtual_keys", "tenant_id")
    _add_string_column("gateway_virtual_keys", "revoked_by")
    _add_uuid_column("provider_credential_refs", "tenant_id")
    _add_uuid_column("provider_credential_grants", "tenant_id")


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = set(inspector.get_table_names())

    def _drop(table: str, column: str, *, index: bool) -> None:
        if table not in tables:
            return
        existing = {c["name"] for c in inspector.get_columns(table)}
        if column not in existing:
            return
        if index:
            indexes = {idx["name"] for idx in inspector.get_indexes(table)}
            name = f"ix_{table}_{column}"
            if name in indexes:
                op.drop_index(name, table_name=table)
        op.drop_column(table, column)

    _drop("provider_credential_grants", "tenant_id", index=True)
    _drop("provider_credential_refs", "tenant_id", index=True)
    _drop("gateway_virtual_keys", "revoked_by", index=False)
    _drop("gateway_virtual_keys", "tenant_id", index=True)
