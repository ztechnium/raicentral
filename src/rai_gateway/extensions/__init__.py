"""Open-core extension foundation (RAI-WP08).

Premium capabilities register as trusted in-process modules against versioned
contracts. Entitlements gate extension *activation* only — core governance and
security never depend on a premium license.
"""

from rai_gateway.extensions.domain import EXTENSION_CONTRACT_V1, ExtensionManifest
from rai_gateway.extensions.registry import ExtensionRegistry, get_extension_registry

__all__ = [
    "EXTENSION_CONTRACT_V1",
    "ExtensionManifest",
    "ExtensionRegistry",
    "get_extension_registry",
]
