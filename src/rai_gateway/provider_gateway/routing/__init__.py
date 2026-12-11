"""Governed routing, load balancing, circuit breakers, and fallback (RAI-WP19)."""

from rai_gateway.provider_gateway.routing.circuit_breaker import (
    CircuitBreakerRegistry,
    circuit_breakers,
)
from rai_gateway.provider_gateway.routing.domain import (
    CircuitState,
    RouteCandidate,
    RouteStrategy,
    SelectionResult,
)
from rai_gateway.provider_gateway.routing.service import RoutingError, RoutingService

__all__ = [
    "CircuitBreakerRegistry",
    "CircuitState",
    "RouteCandidate",
    "RouteStrategy",
    "RoutingError",
    "RoutingService",
    "SelectionResult",
    "circuit_breakers",
]
