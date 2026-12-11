"""saas_tenant_isolation

Revision ID: k7l8m9n0o1p2
Revises: i5j6k7l8m9n0
Create Date: 2026-12-11 08:00:00.000000

RAI-WP39: tenants table + tenant_id on memberships, governance profile,
and event outbox. Migrates the single-organization Community Edition into
a default tenant. No subsidiary / parent_tenant columns.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "k7l8m9n0o1p2"
down_revision: Union[str, None] = "i5j6k7l8m9n0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_TENANT_ID = "00000000-0000-4000-8000-000000000001"


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    if table not in _tables():
        return set()
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    if table not in _tables():
        return set()
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table)}


def _uniques(table: str) -> set[str]:
    if table not in _tables():
        return set()
    names: set[str] = set()
    for uc in sa.inspect(op.get_bind()).get_unique_constraints(table):
        if uc.get("name"):
            names.add(uc["name"])
    return names


def upgrade() -> None:
    if "tenants" not in _tables():
        op.create_table(
            "tenants",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("slug", sa.String(length=128), nullable=False),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=True,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=True,
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("slug", name="uq_tenants_slug"),
        )
        op.create_index("ix_tenants_slug", "tenants", ["slug"])
        op.create_index("ix_tenants_status", "tenants", ["status"])

    # Seed default tenant from the singleton governance profile when present.
    bind = op.get_bind()
    existing = bind.execute(
        sa.text("SELECT id FROM tenants WHERE slug = 'default' LIMIT 1")
    ).scalar()
    if existing is None:
        profile_name = bind.execute(
            sa.text(
                "SELECT name FROM organization_governance_profiles "
                "WHERE singleton_key = 'default' LIMIT 1"
            )
        ).scalar()
        name = profile_name or "Default Tenant"
        bind.execute(
            sa.text(
                """
                INSERT INTO tenants (id, slug, name, status, notes)
                VALUES (
                    CAST(:id AS uuid),
                    'default',
                    :name,
                    'ACTIVE',
                    'Seeded from single-organization Community Edition'
                )
                """
            ),
            {"id": DEFAULT_TENANT_ID, "name": name},
        )
        default_id = DEFAULT_TENANT_ID
    else:
        default_id = str(existing)

    if "tenant_id" not in _columns("organization_governance_profiles"):
        op.add_column(
            "organization_governance_profiles",
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_index(
            "ix_organization_governance_profiles_tenant_id",
            "organization_governance_profiles",
            ["tenant_id"],
            unique=True,
        )
        op.create_foreign_key(
            "fk_gov_profile_tenant",
            "organization_governance_profiles",
            "tenants",
            ["tenant_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    bind.execute(
        sa.text(
            """
            UPDATE organization_governance_profiles
            SET tenant_id = CAST(:tid AS uuid)
            WHERE tenant_id IS NULL
            """
        ),
        {"tid": default_id},
    )

    if "tenant_id" not in _columns("organization_memberships"):
        op.add_column(
            "organization_memberships",
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_index(
            "ix_organization_memberships_tenant_id",
            "organization_memberships",
            ["tenant_id"],
        )
        op.create_foreign_key(
            "fk_membership_tenant",
            "organization_memberships",
            "tenants",
            ["tenant_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    bind.execute(
        sa.text(
            """
            UPDATE organization_memberships
            SET tenant_id = CAST(:tid AS uuid)
            WHERE tenant_id IS NULL
            """
        ),
        {"tid": default_id},
    )

    # Replace membership uniqueness to be tenant-scoped.
    if "uq_membership_user_role" in _uniques("organization_memberships"):
        op.drop_constraint(
            "uq_membership_user_role", "organization_memberships", type_="unique"
        )
    if "uq_membership_user_role_tenant" not in _uniques("organization_memberships"):
        op.create_unique_constraint(
            "uq_membership_user_role_tenant",
            "organization_memberships",
            ["user_id", "role", "tenant_id"],
        )

    if "event_outbox" in _tables() and "tenant_id" not in _columns("event_outbox"):
        op.add_column(
            "event_outbox",
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_index("ix_event_outbox_tenant_id", "event_outbox", ["tenant_id"])
        bind.execute(
            sa.text(
                """
                UPDATE event_outbox
                SET tenant_id = CAST(:tid AS uuid)
                WHERE tenant_id IS NULL
                """
            ),
            {"tid": default_id},
        )


def downgrade() -> None:
    if "event_outbox" in _tables() and "tenant_id" in _columns("event_outbox"):
        if "ix_event_outbox_tenant_id" in _indexes("event_outbox"):
            op.drop_index("ix_event_outbox_tenant_id", table_name="event_outbox")
        op.drop_column("event_outbox", "tenant_id")

    if "organization_memberships" in _tables():
        if "uq_membership_user_role_tenant" in _uniques("organization_memberships"):
            op.drop_constraint(
                "uq_membership_user_role_tenant",
                "organization_memberships",
                type_="unique",
            )
        if "uq_membership_user_role" not in _uniques("organization_memberships"):
            op.create_unique_constraint(
                "uq_membership_user_role",
                "organization_memberships",
                ["user_id", "role"],
            )
        if "tenant_id" in _columns("organization_memberships"):
            op.drop_constraint(
                "fk_membership_tenant", "organization_memberships", type_="foreignkey"
            )
            if "ix_organization_memberships_tenant_id" in _indexes(
                "organization_memberships"
            ):
                op.drop_index(
                    "ix_organization_memberships_tenant_id",
                    table_name="organization_memberships",
                )
            op.drop_column("organization_memberships", "tenant_id")

    if "organization_governance_profiles" in _tables() and "tenant_id" in _columns(
        "organization_governance_profiles"
    ):
        op.drop_constraint(
            "fk_gov_profile_tenant",
            "organization_governance_profiles",
            type_="foreignkey",
        )
        if "ix_organization_governance_profiles_tenant_id" in _indexes(
            "organization_governance_profiles"
        ):
            op.drop_index(
                "ix_organization_governance_profiles_tenant_id",
                table_name="organization_governance_profiles",
            )
        op.drop_column("organization_governance_profiles", "tenant_id")

    if "tenants" in _tables():
        op.drop_table("tenants")
