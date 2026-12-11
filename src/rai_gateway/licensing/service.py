"""Apply signed licenses onto WP08 entitlements without gating Core."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.extensions.domain import ExtensionKind, ExtensionManifest
from rai_gateway.extensions.entitlements import EntitlementService
from rai_gateway.extensions.registry import ExtensionRegistry, get_extension_registry
from rai_gateway.licensing.distribution import DistributionChannel
from rai_gateway.licensing.domain import (
    LICENSE_DOCUMENT_VERSION,
    LicenseDocument,
    LicenseStatus,
    parse_optional_uuid,
)
from rai_gateway.licensing.signing import sign_license_document, verify_license_document


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class LicenseService:
    """Commercial license issue/verify/apply for premium extensions only."""

    def __init__(
        self,
        db: Session,
        *,
        registry: ExtensionRegistry | None = None,
        now_fn: Callable[[], datetime] = _utcnow,
        signing_secret: bytes | None = None,
    ) -> None:
        self._db = db
        self._registry = registry or get_extension_registry()
        self._now_fn = now_fn
        self._signing_secret = signing_secret
        self._entitlements = EntitlementService(
            db, registry=self._registry, now_fn=now_fn
        )

    def issue(
        self,
        *,
        extension_id: str,
        extension_version: str,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        tenant_id: UUID | str | None = None,
        distribution_channel: str = DistributionChannel.PRIVATE_EXTENSION.value,
        features: tuple[str, ...] = (),
        metadata: dict | None = None,
    ) -> LicenseDocument:
        doc = LicenseDocument(
            document_version=LICENSE_DOCUMENT_VERSION,
            extension_id=extension_id,
            extension_version=extension_version,
            tenant_id=parse_optional_uuid(tenant_id),
            issued_at=self._now_fn(),
            valid_from=valid_from,
            valid_to=valid_to,
            distribution_channel=distribution_channel,
            features=features,
            metadata=dict(metadata or {}),
        )
        return sign_license_document(doc, secret=self._signing_secret)

    def evaluate_status(self, document: LicenseDocument) -> LicenseStatus:
        if document.document_version != LICENSE_DOCUMENT_VERSION:
            return LicenseStatus.INVALID
        if not verify_license_document(document, secret=self._signing_secret):
            return LicenseStatus.INVALID
        now = self._now_fn()
        if document.valid_from is not None and now < document.valid_from:
            return LicenseStatus.DOWNGRADED
        if document.valid_to is not None and now >= document.valid_to:
            return LicenseStatus.EXPIRED
        return LicenseStatus.ACTIVE

    def apply_license(self, document: LicenseDocument) -> LicenseStatus:
        """Persist entitlement state from a signed license.

        Core modules are never written here. Invalid/expired licenses force
        premium entitlements inactive (safe downgrade).
        """
        status = self.evaluate_status(document)
        entitlement_status = (
            "ACTIVE" if status == LicenseStatus.ACTIVE else "INACTIVE"
        )
        self._entitlements.upsert_entitlement(
            extension_id=document.extension_id,
            status=entitlement_status,
            valid_from=document.valid_from,
            valid_to=document.valid_to,
            payload={
                "license": document.to_dict(),
                "license_status": status.value,
            },
            updated_by="licensing",
        )
        return status

    def ensure_premium_registered(
        self,
        *,
        extension_id: str,
        version: str,
        display_name: str,
    ) -> ExtensionManifest:
        """Register a premium manifest if missing (test / bootstrap helper)."""
        existing = self._registry.get(extension_id)
        if existing is not None:
            return existing
        manifest = ExtensionManifest(
            extension_id=extension_id,
            version=version,
            display_name=display_name,
            kind=ExtensionKind.PREMIUM,
            description="Premium extension (license-gated activation only)",
        )
        self._registry.register(manifest)
        registered = self._registry.get(extension_id)
        if registered is None:
            raise RuntimeError("Failed to register premium extension manifest")
        return registered

    def is_premium_active(self, extension_id: str) -> bool:
        return self._entitlements.is_extension_active(extension_id)
