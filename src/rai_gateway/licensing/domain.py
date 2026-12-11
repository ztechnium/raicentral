"""Versioned commercial license document types (RAI-WP48)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


LICENSE_DOCUMENT_VERSION = "license.document.v1"


class LicenseStatus(StrEnum):
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"
    DOWNGRADED = "DOWNGRADED"
    INVALID = "INVALID"


@dataclass
class LicenseDocument:
    """Signed entitlement document for one premium extension."""

    document_version: str
    extension_id: str
    extension_version: str
    tenant_id: str | None
    issued_at: datetime
    valid_from: datetime | None
    valid_to: datetime | None
    distribution_channel: str
    features: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    signature: str | None = None

    def canonical_payload(self) -> dict[str, Any]:
        """Payload covered by the signature (excludes signature itself)."""
        return {
            "document_version": self.document_version,
            "extension_id": self.extension_id,
            "extension_version": self.extension_version,
            "tenant_id": self.tenant_id,
            "issued_at": self.issued_at.isoformat(),
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_to": self.valid_to.isoformat() if self.valid_to else None,
            "distribution_channel": self.distribution_channel,
            "features": list(self.features),
            "metadata": dict(self.metadata),
        }

    def to_dict(self) -> dict[str, Any]:
        body = self.canonical_payload()
        body["signature"] = self.signature
        return body


def parse_optional_uuid(value: str | UUID | None) -> str | None:
    if value is None:
        return None
    return str(value)
