"""Extension contract types for the open-core foundation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

EXTENSION_CONTRACT_V1 = "extensions.contract.v1"


class ExtensionKind(StrEnum):
    CORE = "core"
    PREMIUM = "premium"


@dataclass(frozen=True)
class ExtensionManifest:
    """Declarative contribution surface for a trusted module."""

    extension_id: str
    version: str
    display_name: str
    kind: ExtensionKind = ExtensionKind.PREMIUM
    contract_version: str = EXTENSION_CONTRACT_V1
    description: str = ""
    api_prefixes: tuple[str, ...] = ()
    ui_contributions: tuple[str, ...] = ()
    event_types: tuple[str, ...] = ()
    job_handlers: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    migration_revisions: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "extension_id": self.extension_id,
            "version": self.version,
            "display_name": self.display_name,
            "kind": self.kind.value,
            "contract_version": self.contract_version,
            "description": self.description,
            "api_prefixes": list(self.api_prefixes),
            "ui_contributions": list(self.ui_contributions),
            "event_types": list(self.event_types),
            "job_handlers": list(self.job_handlers),
            "permissions": list(self.permissions),
            "migration_revisions": list(self.migration_revisions),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class EntitlementRecord:
    extension_id: str
    status: str
    valid_from: datetime | None
    valid_to: datetime | None
    source: str = "database"

    @property
    def is_active_status(self) -> bool:
        return self.status.upper() == "ACTIVE"
