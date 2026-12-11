"""Backend-authoritative entitlement evaluation for premium extensions."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from rai_gateway.extensions.domain import EntitlementRecord, ExtensionKind
from rai_gateway.extensions.registry import ExtensionRegistry, get_extension_registry
from rai_gateway.models.extensions import ExtensionEntitlement


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EntitlementService:
    """Gates premium extension activation only.

    Core governance paths must never call this service to decide ALLOW/DENY.
    """

    def __init__(
        self,
        db: Session,
        *,
        registry: ExtensionRegistry | None = None,
        now_fn=_utcnow,
    ) -> None:
        self._db = db
        self._registry = registry or get_extension_registry()
        self._now_fn = now_fn

    def get_entitlement(self, extension_id: str) -> EntitlementRecord | None:
        row = (
            self._db.query(ExtensionEntitlement)
            .filter(ExtensionEntitlement.extension_id == extension_id)
            .one_or_none()
        )
        if row is None:
            return None
        return EntitlementRecord(
            extension_id=row.extension_id,
            status=row.status,
            valid_from=row.valid_from,
            valid_to=row.valid_to,
            source="database",
        )

    def is_extension_active(self, extension_id: str) -> bool:
        manifest = self._registry.get(extension_id)
        if manifest is None:
            return False
        if manifest.kind == ExtensionKind.CORE:
            return True
        entitlement = self.get_entitlement(extension_id)
        if entitlement is None or not entitlement.is_active_status:
            return False
        now = self._now_fn()
        if entitlement.valid_from is not None and now < entitlement.valid_from:
            return False
        if entitlement.valid_to is not None and now >= entitlement.valid_to:
            return False
        return True

    def upsert_entitlement(
        self,
        *,
        extension_id: str,
        status: str,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        payload: dict | None = None,
        updated_by: str = "system",
    ) -> ExtensionEntitlement:
        row = (
            self._db.query(ExtensionEntitlement)
            .filter(ExtensionEntitlement.extension_id == extension_id)
            .one_or_none()
        )
        if row is None:
            row = ExtensionEntitlement(extension_id=extension_id)
            self._db.add(row)
        row.status = status
        row.valid_from = valid_from
        row.valid_to = valid_to
        row.payload = payload or {}
        row.updated_by = updated_by
        self._db.commit()
        self._db.refresh(row)
        return row
