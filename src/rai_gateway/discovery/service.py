"""Discovery inventory and bypass scan (RAI-WP38)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.discovery.domain import (
    ABSOLUTE_MAX_FINDINGS_PER_SCAN,
    ABSOLUTE_MAX_INVENTORY,
    DEFAULT_MAX_FINDINGS_PER_SCAN,
    DEFAULT_MAX_INVENTORY,
    DiscoveryFindingStatus,
    DiscoveryFindingType,
    DiscoveryItemStatus,
    DiscoverySource,
)
from rai_gateway.discovery.errors import (
    DiscoveryConflictError,
    DiscoveryLimitError,
    DiscoveryNotFoundError,
)
from rai_gateway.models.discovery import DiscoveryFinding, DiscoveryInventoryItem
from rai_gateway.models.network_bypass import ObservedConnectionEvent


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clamp(value: int, *, default: int, absolute: int) -> int:
    if value <= 0:
        return default
    return min(value, absolute)


class DiscoveryService:
    def __init__(self, db: Session):
        self._db = db

    def upsert_inventory_item(
        self,
        *,
        asset_key: str,
        name: str,
        source: str,
        created_by: str,
        provider: str | None = None,
        destination_hostname: str | None = None,
        runtime_identity_id: UUID | None = None,
        ai_system_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if source not in {s.value for s in DiscoverySource}:
            raise DiscoveryConflictError(f"Invalid discovery source: {source}")
        key = (asset_key or "").strip()
        if not key:
            raise DiscoveryConflictError("asset_key is required")
        if not (name or "").strip():
            raise DiscoveryConflictError("name is required")

        total = self._db.query(DiscoveryInventoryItem).count()
        existing = (
            self._db.query(DiscoveryInventoryItem)
            .filter(DiscoveryInventoryItem.asset_key == key)
            .first()
        )
        if existing is None and total >= ABSOLUTE_MAX_INVENTORY:
            raise DiscoveryLimitError(
                f"Inventory coverage limit reached ({ABSOLUTE_MAX_INVENTORY})"
            )

        if existing is None:
            row = DiscoveryInventoryItem(
                asset_key=key,
                name=name.strip(),
                source=source,
                provider=provider,
                destination_hostname=destination_hostname,
                runtime_identity_id=runtime_identity_id,
                ai_system_id=ai_system_id,
                status=DiscoveryItemStatus.DISCOVERED.value,
                metadata_json=metadata,
                created_by=created_by,
            )
            self._db.add(row)
        else:
            row = existing
            row.name = name.strip()
            row.source = source
            if provider is not None:
                row.provider = provider
            if destination_hostname is not None:
                row.destination_hostname = destination_hostname
            if runtime_identity_id is not None:
                row.runtime_identity_id = runtime_identity_id
            if ai_system_id is not None:
                row.ai_system_id = ai_system_id
                row.status = DiscoveryItemStatus.LINKED.value
            if metadata is not None:
                row.metadata_json = metadata
        self._db.commit()
        self._db.refresh(row)
        return self._serialize_item(row)

    def list_inventory(
        self,
        *,
        source: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        q = self._db.query(DiscoveryInventoryItem)
        if source:
            q = q.filter(DiscoveryInventoryItem.source == source)
        if status:
            q = q.filter(DiscoveryInventoryItem.status == status)
        rows = (
            q.order_by(DiscoveryInventoryItem.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._serialize_item(r) for r in rows]

    def get_inventory_item(self, item_id: UUID) -> dict[str, Any]:
        row = (
            self._db.query(DiscoveryInventoryItem)
            .filter(DiscoveryInventoryItem.id == item_id)
            .first()
        )
        if row is None:
            raise DiscoveryNotFoundError("Discovery inventory item not found")
        return self._serialize_item(row)

    def list_findings(
        self,
        *,
        inventory_item_id: UUID | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        q = self._db.query(DiscoveryFinding)
        if inventory_item_id:
            q = q.filter(DiscoveryFinding.inventory_item_id == inventory_item_id)
        if status:
            q = q.filter(DiscoveryFinding.status == status)
        rows = (
            q.order_by(DiscoveryFinding.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._serialize_finding(r) for r in rows]

    def run_bypass_scan(
        self,
        *,
        created_by: str,
        max_inventory: int = DEFAULT_MAX_INVENTORY,
        max_findings: int = DEFAULT_MAX_FINDINGS_PER_SCAN,
    ) -> dict[str, Any]:
        """Scan observed bypass events into inventory + findings with coverage caps."""
        inv_limit = _clamp(
            max_inventory,
            default=DEFAULT_MAX_INVENTORY,
            absolute=ABSOLUTE_MAX_INVENTORY,
        )
        find_limit = _clamp(
            max_findings,
            default=DEFAULT_MAX_FINDINGS_PER_SCAN,
            absolute=ABSOLUTE_MAX_FINDINGS_PER_SCAN,
        )

        events = (
            self._db.query(ObservedConnectionEvent)
            .filter(ObservedConnectionEvent.bypass_detected.is_(True))
            .order_by(ObservedConnectionEvent.observed_at.desc())
            .limit(inv_limit + find_limit)
            .all()
        )

        inventory_created = 0
        findings_created = 0
        truncated = False
        current_inventory = self._db.query(DiscoveryInventoryItem).count()

        for event in events:
            host = event.destination_hostname or "unknown"
            provider = event.provider_guess or "UNKNOWN_AI"
            asset_key = f"network:{provider}:{host}".lower()

            item = (
                self._db.query(DiscoveryInventoryItem)
                .filter(DiscoveryInventoryItem.asset_key == asset_key)
                .first()
            )
            if item is None:
                if current_inventory >= inv_limit:
                    truncated = True
                    continue
                item = DiscoveryInventoryItem(
                    asset_key=asset_key,
                    name=f"Discovered {provider} via {host}",
                    source=DiscoverySource.NETWORK.value,
                    provider=provider,
                    destination_hostname=host,
                    runtime_identity_id=event.runtime_identity_id,
                    status=DiscoveryItemStatus.DISCOVERED.value,
                    metadata_json={
                        "collector_source": event.collector_source,
                        "action": event.action,
                    },
                    created_by=created_by,
                )
                self._db.add(item)
                self._db.flush()
                current_inventory += 1
                inventory_created += 1

            if findings_created >= find_limit:
                truncated = True
                continue

            existing_finding = (
                self._db.query(DiscoveryFinding)
                .filter(
                    DiscoveryFinding.observed_event_id == event.id,
                    DiscoveryFinding.finding_type
                    == DiscoveryFindingType.BYPASS_EGRESS.value,
                )
                .first()
            )
            if existing_finding is not None:
                continue

            finding = DiscoveryFinding(
                inventory_item_id=item.id,
                finding_type=DiscoveryFindingType.BYPASS_EGRESS.value,
                title=f"Bypass egress to {host}",
                description=(
                    f"Direct AI egress observed to {host} "
                    f"(provider={provider}, action={event.action}). "
                    "Shadow AI / bypass discovery finding — not a certification claim."
                ),
                severity="HIGH" if event.action == "BLOCKED" else "MEDIUM",
                status=DiscoveryFindingStatus.OPEN.value,
                evidence_refs=[
                    {
                        "type": "observed_connection_event",
                        "id": str(event.id),
                        "observed_at": event.observed_at.isoformat()
                        if event.observed_at
                        else None,
                        "gateway_used": event.gateway_used,
                        "bypass_detected": True,
                    }
                ],
                observed_event_id=event.id,
            )
            self._db.add(finding)
            findings_created += 1

        self._db.commit()
        return {
            "scanned_events": len(events),
            "inventory_created": inventory_created,
            "findings_created": findings_created,
            "max_inventory": inv_limit,
            "max_findings": find_limit,
            "truncated": truncated,
            "scanned_at": _utcnow().isoformat(),
        }

    def _serialize_item(self, row: DiscoveryInventoryItem) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "asset_key": row.asset_key,
            "name": row.name,
            "source": row.source,
            "provider": row.provider,
            "destination_hostname": row.destination_hostname,
            "runtime_identity_id": str(row.runtime_identity_id)
            if row.runtime_identity_id
            else None,
            "ai_system_id": str(row.ai_system_id) if row.ai_system_id else None,
            "status": row.status,
            "metadata": row.metadata_json,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    def _serialize_finding(self, row: DiscoveryFinding) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "inventory_item_id": str(row.inventory_item_id),
            "finding_type": row.finding_type,
            "title": row.title,
            "description": row.description,
            "severity": row.severity,
            "status": row.status,
            "evidence_refs": row.evidence_refs,
            "observed_event_id": str(row.observed_event_id)
            if row.observed_event_id
            else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
