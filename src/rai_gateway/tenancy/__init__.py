"""SaaS tenant isolation architecture (RAI-WP39)."""

from rai_gateway.tenancy.context import (
    bind_tenant,
    get_bound_tenant_id,
    require_bound_tenant_id,
    tenant_scope,
)
from rai_gateway.tenancy.domain import (
    DEFAULT_TENANT_SLUG,
    FORBIDDEN_TENANT_FIELDS,
    TENANT_HEADER,
    TenancyMode,
    TenantStatus,
)
from rai_gateway.tenancy.keys import (
    parse_job_envelope,
    tenant_cache_key,
    tenant_event_metadata,
    tenant_job_envelope,
    tenant_storage_key,
)
from rai_gateway.tenancy.scoping import assert_same_tenant, filter_by_tenant
from rai_gateway.tenancy.service import (
    create_tenant,
    ensure_default_tenant,
    export_tenant_summary,
    purge_tenant_record,
    resolve_tenant_for_memberships,
    seed_tenant_owner,
    set_tenant_status,
    tenancy_mode,
)

__all__ = [
    "DEFAULT_TENANT_SLUG",
    "FORBIDDEN_TENANT_FIELDS",
    "TENANT_HEADER",
    "TenancyMode",
    "TenantStatus",
    "assert_same_tenant",
    "bind_tenant",
    "create_tenant",
    "ensure_default_tenant",
    "export_tenant_summary",
    "filter_by_tenant",
    "get_bound_tenant_id",
    "parse_job_envelope",
    "purge_tenant_record",
    "require_bound_tenant_id",
    "resolve_tenant_for_memberships",
    "seed_tenant_owner",
    "set_tenant_status",
    "tenancy_mode",
    "tenant_cache_key",
    "tenant_event_metadata",
    "tenant_job_envelope",
    "tenant_scope",
    "tenant_storage_key",
]
