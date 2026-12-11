"""Extension distribution channel descriptors (RAI-WP48)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class DistributionChannel(StrEnum):
    """Where an extension package is expected to come from.

    Private channel packages are metadata-only in Core — no remote code loading.
    """

    PUBLIC_OSS = "PUBLIC_OSS"
    PRIVATE_EXTENSION = "PRIVATE_EXTENSION"


@dataclass(frozen=True)
class ExtensionPackageDescriptor:
    extension_id: str
    version: str
    channel: DistributionChannel
    package_uri: str | None = None
    checksum_sha256: str | None = None
    requires_signed_license: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "extension_id": self.extension_id,
            "version": self.version,
            "channel": self.channel.value,
            "package_uri": self.package_uri,
            "checksum_sha256": self.checksum_sha256,
            "requires_signed_license": self.requires_signed_license,
            "metadata": dict(self.metadata),
        }


def public_oss_package(
    *,
    extension_id: str,
    version: str,
    package_uri: str | None = None,
) -> ExtensionPackageDescriptor:
    return ExtensionPackageDescriptor(
        extension_id=extension_id,
        version=version,
        channel=DistributionChannel.PUBLIC_OSS,
        package_uri=package_uri,
        requires_signed_license=False,
    )


def private_extension_package(
    *,
    extension_id: str,
    version: str,
    package_uri: str,
    checksum_sha256: str,
) -> ExtensionPackageDescriptor:
    return ExtensionPackageDescriptor(
        extension_id=extension_id,
        version=version,
        channel=DistributionChannel.PRIVATE_EXTENSION,
        package_uri=package_uri,
        checksum_sha256=checksum_sha256,
        requires_signed_license=True,
        metadata={"remote_code_loading": False},
    )
