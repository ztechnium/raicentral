"""In-process trusted extension registry."""

from __future__ import annotations

from threading import RLock

from rai_gateway.extensions.domain import EXTENSION_CONTRACT_V1, ExtensionManifest


class ExtensionRegistry:
    """Explicit allowlist of trusted modules (no remote code loading)."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._manifests: dict[str, ExtensionManifest] = {}

    def register(self, manifest: ExtensionManifest) -> None:
        if manifest.contract_version != EXTENSION_CONTRACT_V1:
            raise ValueError(
                f"Unsupported extension contract {manifest.contract_version!r}; "
                f"expected {EXTENSION_CONTRACT_V1!r}"
            )
        if not manifest.extension_id.strip():
            raise ValueError("extension_id is required")
        with self._lock:
            self._manifests[manifest.extension_id] = manifest

    def get(self, extension_id: str) -> ExtensionManifest | None:
        with self._lock:
            return self._manifests.get(extension_id)

    def list(self) -> list[ExtensionManifest]:
        with self._lock:
            return sorted(self._manifests.values(), key=lambda m: m.extension_id)

    def clear(self) -> None:
        with self._lock:
            self._manifests.clear()


_REGISTRY = ExtensionRegistry()


def get_extension_registry() -> ExtensionRegistry:
    return _REGISTRY
