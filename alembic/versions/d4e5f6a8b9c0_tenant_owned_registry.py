"""Give the registry and organization-wide records a tenant.

``NULL`` means the default tenant, so existing rows need no backfill.

Revision ID: d4e5f6a8b9c0
Revises: c3d4e5f6a8b9
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4e5f6a8b9c0"
down_revision: Union[str, None] = "c3d4e5f6a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = (
    "ai_systems",
    "alert_channel_integrations",
    "content_evaluator_configs",
    "data_access_policies",
    "data_access_receipts",
    "data_sources",
    "delegation_handoff_receipts",
    "departments",
    "derived_assets",
    "discovery_inventory_items",
    "disposal_requests",
    "executive_governance_decisions",
    "external_services",
    "gateway_route_profiles",
    "governance_attestations",
    "governance_evidence_packages",
    "guardrail_configurations",
    "mcp_servers",
    "message_interception_approvals",
    "message_interception_receipts",
    "model_resources",
    "onboarding_sessions",
    "organization_onboarding",
    "peer_trust_receipts",
    "pilot_readiness_evaluations",
    "pilots",
    "policy_sources",
    "portfolio_report_schedules",
    "portfolio_reports",
    "readiness_policies",
    "report_schedules",
    "report_snapshots",
    "risk_review_rule_sets",
    "runtime_attestation_states",
    "runtime_budget_checks",
    "runtime_budget_windows",
    "runtime_budgets",
    "runtime_conversations",
    "sandbox_profiles",
    "sandbox_sessions",
    "tool_resources",
    "webhook_endpoints",
)

_ORG_WIDE = "ai_system_id IS NULL"
# name, table, columns, condition, "constraint" or "index" before this revision
_UNIQUE = (
    (
        "uq_governance_profile_singleton",
        "organization_governance_profiles",
        ["singleton_key"],
        None,
        "constraint",
    ),
    (
        "uq_onboarding_singleton",
        "organization_onboarding",
        ["singleton_key"],
        None,
        "constraint",
    ),
    (
        "uq_runtime_conversation_key",
        "runtime_conversations",
        ["conversation_key"],
        None,
        "constraint",
    ),
    ("uq_department_name", "departments", ["name"], None, "constraint"),
    (
        "uq_gateway_route_profiles_name",
        "gateway_route_profiles",
        ["name"],
        None,
        "constraint",
    ),
    (
        "uq_discovery_inventory_asset_key",
        "discovery_inventory_items",
        ["asset_key"],
        None,
        "constraint",
    ),
    ("uq_sandbox_profile_key", "sandbox_profiles", ["profile_key"], None, "constraint"),
    (
        "uq_portfolio_report_schedule_scope",
        "portfolio_report_schedules",
        ["cadence", "scope_type", "scope_id"],
        None,
        "index",
    ),
    (
        "uq_guardrail_config_org",
        "guardrail_configurations",
        ["template_key"],
        _ORG_WIDE,
        "index",
    ),
    (
        "uq_readiness_policy_rev_default",
        "readiness_policies",
        ["environment", "revision"],
        _ORG_WIDE,
        "index",
    ),
    (
        "uq_risk_review_rules_default_rev",
        "risk_review_rule_sets",
        ["revision"],
        _ORG_WIDE,
        "index",
    ),
    (
        "uq_tool_resources_instance_tool_key",
        "tool_resources",
        ["tool_key"],
        "scope = 'ORGANIZATION'",
        "index",
    ),
    (
        "uq_mcp_servers_instance_server_key",
        "mcp_servers",
        ["server_key"],
        "scope = 'ORGANIZATION'",
        "index",
    ),
    (
        "uq_external_services_instance_service_key",
        "external_services",
        ["service_key"],
        "scope = 'ORGANIZATION'",
        "index",
    ),
    (
        "uq_data_sources_instance_data_source_key",
        "data_sources",
        ["data_source_key"],
        "scope = 'ORGANIZATION'",
        "index",
    ),
)
_TENANT_KEY = "coalesce(tenant_id, '00000000-0000-0000-0000-000000000000'::uuid)"


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("tenant_id", postgresql.UUID(as_uuid=True)))
        op.create_foreign_key(
            f"fk_{table}_tenant",
            table,
            "tenants",
            ["tenant_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
    for name, table, columns, where, kind in _UNIQUE:
        if kind == "constraint":
            op.drop_constraint(name, table, type_="unique")
        else:
            op.drop_index(name, table_name=table)
        op.create_index(
            name,
            table,
            [*columns, sa.text(_TENANT_KEY)],
            unique=True,
            postgresql_where=sa.text(where) if where else None,
        )


def downgrade() -> None:
    # Fails, and changes nothing, when two tenants use the same name.
    for name, table, columns, where, kind in reversed(_UNIQUE):
        op.drop_index(name, table_name=table)
        if kind == "constraint":
            op.create_unique_constraint(name, table, columns)
        else:
            op.create_index(
                name,
                table,
                columns,
                unique=True,
                postgresql_where=sa.text(where) if where else None,
            )
    for table in reversed(_TABLES):
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        op.drop_constraint(f"fk_{table}_tenant", table, type_="foreignkey")
        op.drop_column(table, "tenant_id")
