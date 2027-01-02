"""Tenant isolation for every ORM query (``TENANCY_MODE=multi``).

A session carries the tenant it works for. While it does, a session event adds the
tenant condition to each ORM select, update and delete, so a service cannot forget it.
How a table finds its tenant is derived from the models:

* a table with ``tenant_id`` is compared directly (``NULL`` is the default tenant);
* a table with ``ai_system_id`` follows its AI system;
* any other table follows a foreign key to one of these;
* built-in (``PLATFORM``) catalog rows are visible to every tenant.

Tables that belong to the whole installation are named in ``INSTALLATION_TABLES``. A
test fails when a new table is in neither group. Sessions without a scope (platform
administration, workers, the command line) are not filtered. In ``single`` mode no
session ever has a scope.

Core statements on tables and raw SQL are not covered: do not use them on tenant data.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from uuid import UUID

from sqlalchemy import and_, event, false, inspect, or_, select
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from rai_gateway.core.errors import ErrorCode, RaiException

_KEY = "rai_tenant_scope"

# Identity, platform configuration and the sealed log of the whole installation.
INSTALLATION_TABLES = frozenset(
    {
        "admin_audit",
        "admin_credentials",
        "api_keys",
        "audit_checkpoints",
        "audit_trail_entries",
        "auth_sessions",
        "background_jobs",
        "cases",
        "control_frameworks",
        "control_mappings",
        "control_objectives",
        "control_requirements",
        "email_delivery_attempts",
        "email_verification_tokens",
        "enterprise_risk_references",
        "executions_audit",
        "extension_entitlements",
        "finops_pricing_catalog",
        "onboarding_ai_configuration",
        "onboarding_mutation_receipts",
        "onboarding_provider_probes",
        "password_reset_tokens",
        "policy_documents",
        "policy_obligations",
        "portfolio_projection_state",
        "prompt_allowlist",
        "prompt_rai_rules",
        "prompt_versions",
        "prompts",
        "provider_settings",
        "rag_domains",
        "rag_policies",
        "rag_sources",
        "rai_rules",
        "role_permissions",
        "roles",
        "search_backend_integrations",
        "siem_export_outbox",
        "tenants",
        "user_roles",
        "users",
    }
)

# Their built-in rows are the same for every tenant.
_CATALOGS = frozenset(
    {
        "data_sources",
        "external_services",
        "mcp_servers",
        "model_resources",
        "policy_sources",
        "tool_resources",
    }
)
_BUILT_IN = "PLATFORM"


@dataclass(frozen=True)
class TenantScope:
    """``tenant_id`` is ``None`` for a user without a tenant: they see no rows."""

    tenant_id: UUID | None
    is_default: bool = False


# ------------------------------------------------------------------ the scope


def multi_tenant() -> bool:
    from rai_gateway.tenancy.domain import TenancyMode
    from rai_gateway.tenancy.service import tenancy_mode

    return tenancy_mode() == TenancyMode.MULTI


def current_scope(db: Session) -> TenantScope | None:
    return db.info.get(_KEY)


def session_tenant_id(db: Session | None) -> UUID | None:
    """Tenant id for caching: prefer ``db.info`` scope, then ContextVar binding."""
    from rai_gateway.tenancy.context import get_bound_tenant_id

    if db is not None:
        scope = current_scope(db)
        if scope is not None:
            return scope.tenant_id
    return get_bound_tenant_id()


def set_scope(db: Session, scope: TenantScope | None) -> None:
    if scope is None:
        db.info.pop(_KEY, None)
    else:
        db.info[_KEY] = scope


def scope_for_tenant(db: Session, tenant_id: UUID | None) -> TenantScope | None:
    """The scope of a tenant; ``None`` when the installation has one tenant."""
    if not multi_tenant():
        return None
    from rai_gateway.models.tenancy import Tenant
    from rai_gateway.tenancy.service import default_tenant_slug

    default_id = db.execute(
        select(Tenant.id).where(Tenant.slug == default_tenant_slug())
    ).scalar()
    tenant_id = tenant_id or default_id
    return TenantScope(tenant_id, is_default=tenant_id == default_id)


def scope_to_user(db: Session, principal: Any, requested_tenant_id: str | None) -> None:
    """Limit the session to the user's tenant.

    A platform administrator without a membership stays unscoped. Anybody else without
    a usable tenant sees nothing.
    """
    if not multi_tenant():
        return
    from rai_gateway.core.authorization import resolve_tenant_context

    try:
        tenant = resolve_tenant_context(
            db, principal, requested_tenant_id=requested_tenant_id
        )
    except RaiException:
        set_scope(db, None if principal.is_platform_admin() else TenantScope(None))
        return
    set_scope(db, scope_for_tenant(db, tenant.tenant_id))


def scope_to_agent(db: Session, agent_id: UUID) -> None:
    """Limit the session to the tenant of an agent that just authenticated."""
    if not multi_tenant() or current_scope(db) is not None:
        return
    from rai_gateway.models.registry import Agent, AISystem

    row = db.execute(
        select(AISystem.tenant_id)
        .join(Agent, Agent.ai_system_id == AISystem.id)
        .where(Agent.id == agent_id)
    ).one_or_none()
    scope = TenantScope(None) if row is None else scope_for_tenant(db, row[0])
    set_scope(db, scope)


@contextmanager
def tenant_scope(db: Session, scope: TenantScope | None) -> Iterator[None]:
    before = current_scope(db)
    set_scope(db, scope)
    try:
        yield
    finally:
        set_scope(db, before)


def tenant_scopes(db: Session) -> list[TenantScope | None]:
    """What a worker loops over: each active tenant, or ``[None]`` when single."""
    if not multi_tenant():
        return [None]
    from rai_gateway.models.tenancy import Tenant
    from rai_gateway.tenancy.domain import TenantStatus

    ids = db.execute(
        select(Tenant.id)
        .where(Tenant.status == TenantStatus.ACTIVE.value)
        .order_by(Tenant.created_at)
    ).scalars()
    return [scope_for_tenant(db, tenant_id) for tenant_id in ids.all()]


# -------------------------------------------------------------- the conditions


def _tables() -> dict[str, Any]:
    import importlib
    import pkgutil

    import rai_gateway.models as models

    for module in pkgutil.iter_modules(models.__path__):
        importlib.import_module(f"{models.__name__}.{module.name}")
    from rai_gateway.models.database import Base

    return dict(Base.metadata.tables)


@lru_cache(maxsize=1)
def ownership_links() -> dict[str, tuple[str, str] | None]:
    """Table → ``(column, parent table)``, or ``None`` when it has ``tenant_id`` only.

    A required link wins over an optional one, because a row without its optional
    parent has no owner and is hidden.
    """
    tables = _tables()
    links: dict[str, tuple[str, str] | None] = {}
    for name, table in tables.items():
        if name in INSTALLATION_TABLES:
            continue
        if "ai_system_id" in table.c and name != "ai_systems":
            links[name] = ("ai_system_id", "ai_systems")
        elif "tenant_id" in table.c:
            links[name] = None

    def follow(*, required: bool) -> bool:
        for name, table in tables.items():
            if name in links or name in INSTALLATION_TABLES:
                continue
            for key in sorted(table.foreign_keys, key=lambda k: k.parent.name):
                parent = key.column.table.name
                if key.parent.nullable is required or parent == name:
                    continue
                if parent in links and key.column.name == "id":
                    links[name] = (key.parent.name, parent)
                    return True
        return False

    while follow(required=True) or follow(required=False):
        pass
    return links


def _condition(columns: Any, name: str, scope: TenantScope) -> Any:
    """The rows of table ``name`` that ``scope`` may see."""
    if scope.tenant_id is None:
        return false()
    link = ownership_links()[name]
    own = None
    if "tenant_id" in _table(name).c:
        own = columns.tenant_id == scope.tenant_id
        if scope.is_default:
            own = or_(own, columns.tenant_id.is_(None))
        if name in _CATALOGS:
            own = or_(own, columns.scope == _BUILT_IN)
    if link is None:
        return own
    column, parent = link
    parent_table = _table(parent)
    through = getattr(columns, column).in_(
        select(parent_table.c.id).where(_condition(parent_table.c, parent, scope))
    )
    if own is None:
        return through
    # An organization-wide row has no AI system. One with a system follows it.
    return or_(through, and_(getattr(columns, column).is_(None), own))


def _table(name: str) -> Any:
    from rai_gateway.models.database import Base

    return Base.metadata.tables[name]


@lru_cache(maxsize=4096)
def _criteria(scope: TenantScope, tables: frozenset[str]) -> tuple[Any, ...]:
    from rai_gateway.models.database import Base

    return tuple(
        with_loader_criteria(
            mapper.class_,
            _condition(mapper.class_, mapper.local_table.name, scope),
            include_aliases=True,
            propagate_to_loaders=False,
        )
        for mapper in Base.registry.mappers
        if mapper.local_table.name in tables
    )


_tables_by_statement: dict[Any, frozenset[str]] = {}
_NAME = re.compile(r"\w+")


def _tables_in(statement: Any, dialect: Any) -> frozenset[str]:
    """The owned tables whose name appears in the SQL, eager joins included.

    Reading the SQL cannot miss a table, and one too many does no harm. The answer is
    kept per statement shape, because compiling is the slow part.
    """
    cache_key = statement._generate_cache_key()
    shape = cache_key.key if cache_key is not None else None
    found = _tables_by_statement.get(shape) if shape is not None else None
    if found is None:
        words = set(_NAME.findall(str(statement.compile(dialect=dialect))))
        found = frozenset(words & ownership_links().keys())
        if shape is not None:
            if len(_tables_by_statement) >= 4096:
                _tables_by_statement.clear()
            _tables_by_statement[shape] = found
    return found


@event.listens_for(Session, "do_orm_execute")
def _filter_by_tenant(state: ORMExecuteState) -> None:
    scope = current_scope(state.session)
    # A column load refreshes an object the session already holds.
    if scope is None or state.is_column_load:
        return
    if state.is_select or state.is_update or state.is_delete:
        dialect = state.session.get_bind().dialect
        tables = _tables_in(state.statement, dialect)
        if tables:
            state.statement = state.statement.options(*_criteria(scope, tables))


@event.listens_for(Session, "before_flush")
def _own_new_rows(session: Session, _context: Any, _instances: Any) -> None:
    """Stamp new rows, and refuse a link to another tenant's row."""
    scope = current_scope(session)
    if scope is None:
        return
    links = ownership_links()
    to_check: set[tuple[str, Any]] = set()
    for row in [*session.new, *session.dirty]:
        state = inspect(row)
        name = state.mapper.local_table.name
        if name not in links:
            continue
        is_new = row in session.new
        if is_new:
            if scope.tenant_id is None:
                raise _refused()
            built_in = name in _CATALOGS and row.scope == _BUILT_IN
            if hasattr(row, "tenant_id") and row.tenant_id is None and not built_in:
                row.tenant_id = scope.tenant_id
        if links[name] is not None:
            column, parent = links[name]
            key = state.mapper.get_property_by_column(_table(name).c[column]).key
            value = getattr(row, key)
            if value is not None and (is_new or state.attrs[key].history.added):
                to_check.add((parent, value))
    if not to_check:
        return
    pending = {
        (inspect(row).mapper.local_table.name, str(getattr(row, "id", None)))
        for row in session.new
    }
    with session.no_autoflush:
        for parent, value in to_check:
            if (parent, str(value)) in pending:
                continue
            table = _table(parent)
            found = session.connection().execute(
                select(table.c.id).where(
                    table.c.id == value, _condition(table.c, parent, scope)
                )
            )
            if found.first() is None:
                raise _refused()


def _refused() -> RaiException:
    return RaiException(
        error_code=ErrorCode.NOT_ALLOWED,
        message="The record belongs to another tenant or does not exist",
    )
