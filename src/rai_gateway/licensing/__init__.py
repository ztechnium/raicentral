"""Commercial licensing and distribution infrastructure (RAI-WP48).

License gates apply to premium extension activation only. Core governance
never depends on a license check.
"""

from rai_gateway.licensing.distribution import (
    DistributionChannel,
    ExtensionPackageDescriptor,
)
from rai_gateway.licensing.domain import (
    LICENSE_DOCUMENT_VERSION,
    LicenseDocument,
    LicenseStatus,
)
from rai_gateway.licensing.service import LicenseService
from rai_gateway.licensing.signing import sign_license_document, verify_license_document

__all__ = [
    "LICENSE_DOCUMENT_VERSION",
    "DistributionChannel",
    "ExtensionPackageDescriptor",
    "LicenseDocument",
    "LicenseService",
    "LicenseStatus",
    "sign_license_document",
    "verify_license_document",
]
