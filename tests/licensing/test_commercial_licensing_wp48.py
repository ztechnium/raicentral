"""RAI-WP48 commercial licensing and distribution tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from rai_gateway.extensions.domain import ExtensionKind, ExtensionManifest
from rai_gateway.extensions.registry import ExtensionRegistry
from rai_gateway.licensing.distribution import (
    DistributionChannel,
    private_extension_package,
    public_oss_package,
)
from rai_gateway.licensing.domain import LICENSE_DOCUMENT_VERSION, LicenseStatus
from rai_gateway.licensing.guards import assert_core_paths_ungated
from rai_gateway.licensing.service import LicenseService
from rai_gateway.licensing.signing import sign_license_document, verify_license_document


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
SECRET = b"wp48-test-signing-secret"


@pytest.fixture()
def registry() -> ExtensionRegistry:
    reg = ExtensionRegistry()
    reg.register(
        ExtensionManifest(
            extension_id="premium.siem.connector",
            version="1.0.0",
            display_name="Premium SIEM Connector",
            kind=ExtensionKind.PREMIUM,
        )
    )
    reg.register(
        ExtensionManifest(
            extension_id="core.governance",
            version="1.0.0",
            display_name="Core Governance",
            kind=ExtensionKind.CORE,
        )
    )
    return reg


def test_issue_and_verify_signed_license(db_session, registry) -> None:
    svc = LicenseService(db_session, registry=registry, signing_secret=SECRET)
    now = datetime.now(timezone.utc)
    doc = svc.issue(
        extension_id="premium.siem.connector",
        extension_version="1.0.0",
        valid_from=now - timedelta(minutes=1),
        valid_to=now + timedelta(days=30),
        distribution_channel=DistributionChannel.PRIVATE_EXTENSION.value,
        features=("siem.export",),
    )
    assert doc.document_version == LICENSE_DOCUMENT_VERSION
    assert doc.signature and doc.signature.startswith("hmac-sha256:")
    assert verify_license_document(doc, secret=SECRET) is True
    assert svc.evaluate_status(doc) == LicenseStatus.ACTIVE


def test_tampered_license_is_invalid(db_session, registry) -> None:
    svc = LicenseService(db_session, registry=registry, signing_secret=SECRET)
    now = datetime.now(timezone.utc)
    doc = svc.issue(
        extension_id="premium.siem.connector",
        extension_version="1.0.0",
        valid_from=now - timedelta(minutes=1),
        valid_to=now + timedelta(days=30),
    )
    doc.features = ("siem.export", "tampered-feature")
    assert verify_license_document(doc, secret=SECRET) is False
    assert svc.evaluate_status(doc) == LicenseStatus.INVALID
    status = svc.apply_license(doc)
    assert status == LicenseStatus.INVALID
    assert svc.is_premium_active("premium.siem.connector") is False


def test_apply_active_license_then_expiry_downgrade(db_session, registry) -> None:
    fixed_now = datetime(2026, 6, 1, tzinfo=timezone.utc)

    def now_fn() -> datetime:
        return fixed_now

    svc = LicenseService(
        db_session, registry=registry, now_fn=now_fn, signing_secret=SECRET
    )
    doc = svc.issue(
        extension_id="premium.siem.connector",
        extension_version="1.0.0",
        valid_from=fixed_now - timedelta(days=1),
        valid_to=fixed_now + timedelta(days=1),
    )
    assert svc.apply_license(doc) == LicenseStatus.ACTIVE
    assert svc.is_premium_active("premium.siem.connector") is True

    # Advance clock past valid_to → safe downgrade.
    later = fixed_now + timedelta(days=2)

    def later_fn() -> datetime:
        return later

    svc_later = LicenseService(
        db_session, registry=registry, now_fn=later_fn, signing_secret=SECRET
    )
    # Re-sign not required; evaluate uses validity window.
    expired_status = svc_later.evaluate_status(doc)
    assert expired_status == LicenseStatus.EXPIRED
    assert svc_later.apply_license(doc) == LicenseStatus.EXPIRED
    assert svc_later.is_premium_active("premium.siem.connector") is False
    # Core extension remains active without a license.
    assert svc_later.is_premium_active("core.governance") is True


def test_private_vs_public_distribution_descriptors() -> None:
    public = public_oss_package(
        extension_id="core.sample", version="1.0.0", package_uri="https://example/oss"
    )
    private = private_extension_package(
        extension_id="premium.siem.connector",
        version="1.0.0",
        package_uri="https://private.example/siem-1.0.0.tgz",
        checksum_sha256="abc123",
    )
    assert public.channel == DistributionChannel.PUBLIC_OSS
    assert public.requires_signed_license is False
    assert private.channel == DistributionChannel.PRIVATE_EXTENSION
    assert private.requires_signed_license is True
    assert private.metadata.get("remote_code_loading") is False


def test_core_governance_packages_do_not_import_licensing() -> None:
    assert_core_paths_ungated(src_root=SRC_ROOT)


def test_resign_helper_roundtrip() -> None:
    from rai_gateway.licensing.domain import LicenseDocument

    doc = LicenseDocument(
        document_version=LICENSE_DOCUMENT_VERSION,
        extension_id="premium.siem.connector",
        extension_version="1.0.0",
        tenant_id=None,
        issued_at=datetime.now(timezone.utc),
        valid_from=None,
        valid_to=None,
        distribution_channel=DistributionChannel.PRIVATE_EXTENSION.value,
    )
    signed = sign_license_document(doc, secret=SECRET)
    assert verify_license_document(signed, secret=SECRET) is True
