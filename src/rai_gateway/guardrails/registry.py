"""In-process guardrail provider registry (trusted modules only)."""

from __future__ import annotations

from threading import RLock
from typing import Any

from rai_gateway.guardrails.providers.base import GuardrailProvider
from rai_gateway.guardrails.providers.custom import (
    CustomEvaluateFn,
    CustomGuardrailProvider,
)
from rai_gateway.guardrails.providers.local import LocalGuardrailProvider


class GuardrailProviderRegistry:
    def __init__(self) -> None:
        self._lock = RLock()
        self._providers: dict[str, GuardrailProvider] = {}

    def register(self, provider: GuardrailProvider) -> None:
        provider_id = getattr(provider, "provider_id", "").strip()
        if not provider_id:
            raise ValueError("provider_id is required")
        with self._lock:
            self._providers[provider_id.lower()] = provider

    def register_callable(
        self, provider_id: str, evaluate_fn: CustomEvaluateFn
    ) -> None:
        self.register(CustomGuardrailProvider(provider_id, evaluate_fn))

    def get(self, provider_id: str) -> GuardrailProvider | None:
        with self._lock:
            return self._providers.get(provider_id.lower())

    def require(self, provider_id: str) -> GuardrailProvider:
        provider = self.get(provider_id)
        if provider is None:
            raise KeyError(f"Unknown guardrail provider: {provider_id}")
        return provider

    def list_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._providers.keys())

    def clear(self) -> None:
        with self._lock:
            self._providers.clear()

    def ensure_defaults(self) -> None:
        with self._lock:
            if "local" not in self._providers:
                self._providers["local"] = LocalGuardrailProvider()


_REGISTRY = GuardrailProviderRegistry()
_REGISTRY.ensure_defaults()


def get_guardrail_registry() -> GuardrailProviderRegistry:
    return _REGISTRY


def register_guardrail_provider(
    name: str, provider: GuardrailProvider | CustomEvaluateFn
) -> None:
    """Register a local or custom provider. Callables become CustomGuardrailProvider."""
    registry = get_guardrail_registry()
    evaluate = getattr(provider, "evaluate", None)
    if evaluate is not None and callable(evaluate) and not isinstance(provider, type):
        provider_id = str(getattr(provider, "provider_id", "") or "").lower()
        if provider_id and provider_id == name.lower():
            registry.register(provider)  # type: ignore[arg-type]
            return

        def _adapt(request: Any, _inner: Any = provider) -> Any:
            return _inner.evaluate(request)

        registry.register_callable(name, _adapt)
        return
    if callable(provider) and not isinstance(provider, type):
        registry.register_callable(name, provider)  # type: ignore[arg-type]
        return
    raise TypeError("provider must implement evaluate() or be a callable")


def reset_guardrail_registry_for_tests() -> None:
    registry = get_guardrail_registry()
    registry.clear()
    registry.ensure_defaults()


def describe_providers() -> list[dict[str, Any]]:
    registry = get_guardrail_registry()
    registry.ensure_defaults()
    return [
        {"provider_id": pid, "builtin": pid == "local"} for pid in registry.list_ids()
    ]
