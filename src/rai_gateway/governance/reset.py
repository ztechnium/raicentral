"""Organization reset: erase every piece of organization data.

Destructive and irreversible. The acting organization admin keeps their account
and gets a fresh ORGANIZATION_ADMIN membership, so they can immediately start
onboarding a brand-new organization. Everyone else loses access (memberships and
sessions are removed).

What survives:
  * schema bookkeeping (``alembic_version``)
  * identity and RBAC (``users``, ``admin_credentials``, ``roles``,
    ``role_permissions``, ``user_roles``) and the acting admin's session
  * the tenant row(s), so the instance keeps its tenancy anchor

Everything else registered on ``Base.metadata`` is emptied, including both
audit-chain tables (they must be cleared together or the verifier reports
tampering), then reference seeds are re-created.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from rai_gateway.core.config import settings
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.core.observability import logger
from rai_gateway.core.tenant_scope import multi_tenant
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.models.database import Base

PRESERVED_TABLES: frozenset[str] = frozenset(
    {
        "alembic_version",
        "users",
        "admin_credentials",
        "roles",
        "role_permissions",
        "user_roles",
        "tenants",
    }
)

CONFIRMATION_PHRASE = "DELETE ALL DATA"


def _import_all_models() -> None:
    """Make sure every model module has registered its tables on ``Base``."""
    import importlib
    import pkgutil

    import rai_gateway.models as models_pkg

    for info in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"{models_pkg.__name__}.{info.name}")


def _wipe_database(db: Session, *, keep_user_id: str) -> dict[str, int]:
    from rai_gateway.models.auth import AuthSession

    _import_all_models()
    counts: dict[str, int] = {}
    # Dependents first. ``sorted_tables`` is parent-before-child.
    for table in reversed(Base.metadata.sorted_tables):
        if table.name in PRESERVED_TABLES or table.name == AuthSession.__tablename__:
            continue
        result = db.execute(delete(table))
        if result.rowcount:
            counts[table.name] = int(result.rowcount)

    # Remove synthetic demo accounts (created by the dashboard demo seed) so the
    # demo data can be seeded again. Real users are never touched.
    from rai_gateway.models.database import AdminCredential, UserAccount, UserRole

    demo = UserAccount.user_id.like("e2e-%") & (UserAccount.user_id != keep_user_id)
    demo_ids = [row[0] for row in db.query(UserAccount.user_id).filter(demo).all()]
    if demo_ids:
        db.execute(delete(AuthSession).where(AuthSession.user_id.in_(demo_ids)))
        db.execute(delete(UserRole).where(UserRole.user_id.in_(demo_ids)))
        db.execute(delete(AdminCredential).where(AdminCredential.user_id.in_(demo_ids)))
        db.execute(delete(UserAccount).where(UserAccount.user_id.in_(demo_ids)))

    # Revoke every other user's sessions; the acting admin stays signed in.
    db.execute(delete(AuthSession).where(AuthSession.user_id != keep_user_id))
    return counts


def _wipe_source_files() -> int:
    root = Path(settings.onboarding_source_storage_root).resolve()
    removed = 0
    for sub in ("staging", "objects"):
        directory = root / sub
        if not directory.is_dir() or directory.is_symlink():
            continue
        for child in directory.iterdir():
            try:
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                removed += 1
            except OSError as exc:  # best effort; reported in logs
                logger.warning("org_reset_source_cleanup_failed", error=str(exc))
    return removed


def _flush_caches(tenant_id: Any) -> None:
    """Best-effort cache invalidation; failures must not abort the reset."""
    try:
        from rai_gateway.provider_gateway.caching.store import response_cache_store

        if tenant_id is not None:
            response_cache_store.invalidate_tenant(tenant_id)
        response_cache_store.bump_epoch()
    except Exception as exc:
        logger.warning("org_reset_response_cache_failed", error=str(exc))
    try:
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        shared_policy_cache.invalidate_fast_paths("organization.reset")
    except Exception as exc:
        logger.warning("org_reset_policy_cache_failed", error=str(exc))


def reset_organization(
    db: Session,
    *,
    actor_user_id: str,
    tenant_id: Any,
    trace_id: str = "",
) -> dict[str, Any]:
    """Erase all organization data and re-seed a blank organization."""
    if multi_tenant():
        # Every table is emptied, so this would erase the other tenants too.
        raise RaiException(
            error_code=ErrorCode.NOT_ALLOWED,
            message="Organization reset is not available in multi-tenant mode",
        )
    from rai_gateway.governance.service import GovernanceService
    from rai_gateway.models.governance import (
        OrganizationGovernanceProfile,
        OrganizationMembership,
    )
    from rai_gateway.services.admin_console import (
        _ensure_default_rbac_seed,
        forget_bootstrap_check,
    )

    logger.warning(
        "organization_reset_started", actor_user_id=actor_user_id, trace_id=trace_id
    )
    try:
        counts = _wipe_database(db, keep_user_id=actor_user_id)

        # Blank profile + the acting admin as the sole organization admin.
        db.add(
            OrganizationGovernanceProfile(
                singleton_key="default",
                tenant_id=tenant_id,
                name="Organization",
                legal_name="Organization",
                updated_by=actor_user_id,
            )
        )
        db.add(
            OrganizationMembership(
                user_id=actor_user_id,
                tenant_id=tenant_id,
                role=GovernanceRole.ORGANIZATION_ADMIN.value,
                status="ACTIVE",
                created_by=actor_user_id,
            )
        )
        db.flush()
        GovernanceService(db).list_departments()  # re-seeds default departments
        db.commit()
    except Exception:
        db.rollback()
        logger.error("organization_reset_failed", actor_user_id=actor_user_id)
        raise

    _ensure_default_rbac_seed(db)
    forget_bootstrap_check()
    files_removed = _wipe_source_files()
    _flush_caches(tenant_id)

    summary = {
        "status": "RESET",
        "tables_cleared": len(counts),
        "rows_deleted": sum(counts.values()),
        "source_files_removed": files_removed,
    }
    logger.warning(
        "organization_reset_completed",
        actor_user_id=actor_user_id,
        trace_id=trace_id,
        **summary,
    )
    return summary
