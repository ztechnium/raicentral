"""Route profile CRUD, load balancing, and policy-checked selection (RAI-WP19)."""

from __future__ import annotations

import random
import threading
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.core.tenant_scope import session_tenant_id
from rai_gateway.models.gateway_routing import GatewayRouteProfile
from rai_gateway.provider_gateway.model_management.domain import AllowlistEffect
from rai_gateway.provider_gateway.model_management.service import ModelManagementService
from rai_gateway.provider_gateway.routing.circuit_breaker import (
    CircuitBreakerRegistry,
    circuit_breakers,
)
from rai_gateway.provider_gateway.routing.domain import (
    CandidateDecision,
    CircuitState,
    RouteCandidate,
    RouteProfileView,
    RouteStatus,
    RouteStrategy,
    SelectionResult,
)


class RoutingError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class RoutingService:
    def __init__(
        self,
        db: Session,
        *,
        breakers: CircuitBreakerRegistry | None = None,
        catalog: ModelManagementService | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._db = db
        self._breakers = breakers or circuit_breakers
        self._catalog = catalog or ModelManagementService(db)
        self._rng = rng or random.Random()

    # --- CRUD -----------------------------------------------------------------

    def create_profile(
        self,
        *,
        name: str,
        strategy: str | RouteStrategy = RouteStrategy.PRIORITY,
        candidates: list[dict[str, Any]] | list[RouteCandidate],
        required_residency: str | None = None,
        circuit_failure_threshold: int = 3,
        circuit_recovery_seconds: int = 30,
        metadata: dict[str, Any] | None = None,
        created_by: str | None = None,
        status: str | RouteStatus = RouteStatus.ACTIVE,
    ) -> RouteProfileView:
        key = name.strip()
        if not key:
            raise RoutingError("INVALID_NAME", "route name is required")
        existing = (
            self._db.query(GatewayRouteProfile)
            .filter(GatewayRouteProfile.name == key)
            .first()
        )
        if existing is not None:
            raise RoutingError("ROUTE_EXISTS", f"route already exists: {key}")
        parsed = self._parse_candidates(candidates)
        if not parsed:
            raise RoutingError("NO_CANDIDATES", "at least one candidate is required")
        row = GatewayRouteProfile(
            name=key,
            strategy=self._strategy(strategy).value,
            status=self._status(status).value,
            required_residency=required_residency,
            candidates=[c.to_dict() for c in parsed],
            circuit_failure_threshold=max(1, int(circuit_failure_threshold)),
            circuit_recovery_seconds=max(1, int(circuit_recovery_seconds)),
            metadata_=dict(metadata or {}),
            created_by=created_by,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        view = self._to_view(row)
        self._invalidate_cache(view.name, tenant_id=session_tenant_id(self._db))
        return view

    def get_profile(self, name: str) -> RouteProfileView:
        key = name.strip()
        from rai_gateway.core.tenant_scope import session_tenant_id
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        tid = session_tenant_id(self._db)
        cached = shared_policy_cache.get(
            PolicyCacheNamespace.ROUTE_PROFILE, key, tenant_id=tid
        )
        if cached is not None:
            p = cached.payload
            return RouteProfileView(
                id=UUID(p["id"]),
                name=p["name"],
                strategy=RouteStrategy(p["strategy"]),
                status=RouteStatus(p["status"]),
                required_residency=p["required_residency"],
                candidates=[RouteCandidate.from_dict(c) for c in p["candidates"]],
                circuit_failure_threshold=int(p["circuit_failure_threshold"]),
                circuit_recovery_seconds=int(p["circuit_recovery_seconds"]),
                metadata=dict(p["metadata"]),
            )
        view = self._to_view(self._require_row(key))
        shared_policy_cache.put(
            PolicyCacheNamespace.ROUTE_PROFILE,
            key,
            {
                "id": str(view.id),
                "name": view.name,
                "strategy": view.strategy.value,
                "status": view.status.value,
                "required_residency": view.required_residency,
                "candidates": [c.to_dict() for c in view.candidates],
                "circuit_failure_threshold": view.circuit_failure_threshold,
                "circuit_recovery_seconds": view.circuit_recovery_seconds,
                "metadata": dict(view.metadata),
            },
            ttl_seconds=60.0,
            tenant_id=tid,
        )
        return view

    def list_profiles(self) -> list[RouteProfileView]:
        rows = (
            self._db.query(GatewayRouteProfile)
            .order_by(GatewayRouteProfile.name.asc())
            .all()
        )
        return [self._to_view(r) for r in rows]

    def update_profile(
        self,
        name: str,
        *,
        strategy: str | RouteStrategy | None = None,
        candidates: list[dict[str, Any]] | list[RouteCandidate] | None = None,
        required_residency: str | None = None,
        clear_residency: bool = False,
        circuit_failure_threshold: int | None = None,
        circuit_recovery_seconds: int | None = None,
        status: str | RouteStatus | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> RouteProfileView:
        row = self._require_row(name)
        if strategy is not None:
            row.strategy = self._strategy(strategy).value
        if candidates is not None:
            parsed = self._parse_candidates(candidates)
            if not parsed:
                raise RoutingError(
                    "NO_CANDIDATES", "at least one candidate is required"
                )
            row.candidates = [c.to_dict() for c in parsed]
        if clear_residency:
            row.required_residency = None
        elif required_residency is not None:
            row.required_residency = required_residency
        if circuit_failure_threshold is not None:
            row.circuit_failure_threshold = max(1, int(circuit_failure_threshold))
        if circuit_recovery_seconds is not None:
            row.circuit_recovery_seconds = max(1, int(circuit_recovery_seconds))
        if status is not None:
            row.status = self._status(status).value
        if metadata is not None:
            row.metadata_ = dict(metadata)
        self._db.commit()
        self._db.refresh(row)
        view = self._to_view(row)
        self._invalidate_cache(view.name, tenant_id=session_tenant_id(self._db))
        return view

    def _invalidate_cache(
        self, name: str | None = None, *, tenant_id: UUID | None = None
    ) -> None:
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        tid = tenant_id
        if name is not None:
            shared_policy_cache.invalidate_local_key(
                PolicyCacheNamespace.ROUTE_PROFILE, name, tenant_id=tid
            )

    # --- Selection ------------------------------------------------------------

    def select(
        self,
        route_name: str,
        *,
        runtime_identity_id: UUID | None = None,
        required_residency: str | None = None,
        exclude_keys: set[str] | None = None,
    ) -> SelectionResult:
        """Return load-balanced primary + ordered eligible fallbacks."""
        view = self.get_profile(route_name)
        if view.status != RouteStatus.ACTIVE:
            raise RoutingError("ROUTE_INACTIVE", f"route is inactive: {route_name}")

        residency = required_residency or view.required_residency
        excluded = exclude_keys or set()
        decisions: list[CandidateDecision] = []
        eligible: list[RouteCandidate] = []

        for cand in view.candidates:
            if not cand.enabled:
                decisions.append(
                    CandidateDecision(
                        candidate=cand,
                        eligible=False,
                        circuit_state=CircuitState.CLOSED,
                        reason_codes=["CANDIDATE_DISABLED"],
                    )
                )
                continue
            if not cand.provider or not cand.model_name:
                decisions.append(
                    CandidateDecision(
                        candidate=cand,
                        eligible=False,
                        circuit_state=CircuitState.CLOSED,
                        reason_codes=["CANDIDATE_INVALID"],
                    )
                )
                continue
            if cand.key() in excluded:
                decisions.append(
                    CandidateDecision(
                        candidate=cand,
                        eligible=False,
                        circuit_state=CircuitState.CLOSED,
                        reason_codes=["ALREADY_TRIED"],
                    )
                )
                continue

            circuit = self._breakers.state(
                cand.key(),
                failure_threshold=view.circuit_failure_threshold,
                recovery_seconds=float(view.circuit_recovery_seconds),
            )
            # Selection is side-effect free: OPEN is skipped; HALF_OPEN stays
            # eligible and the proxy acquires the single probe via allow_request.
            if circuit == CircuitState.OPEN:
                decisions.append(
                    CandidateDecision(
                        candidate=cand,
                        eligible=False,
                        circuit_state=circuit,
                        reason_codes=["CIRCUIT_OPEN"],
                    )
                )
                continue

            allow = self._catalog.evaluate_allowlist(
                provider=cand.provider,
                model_name=cand.model_name,
                runtime_identity_id=runtime_identity_id,
                required_residency=residency,
            )
            if allow.effect != AllowlistEffect.ALLOW:
                decisions.append(
                    CandidateDecision(
                        candidate=cand,
                        eligible=False,
                        circuit_state=circuit,
                        reason_codes=list(allow.reason_codes) or ["POLICY_DENY"],
                    )
                )
                continue

            decisions.append(
                CandidateDecision(
                    candidate=cand,
                    eligible=True,
                    circuit_state=circuit,
                    reason_codes=["ELIGIBLE"],
                )
            )
            eligible.append(cand)

        ordered = self._order_eligible(eligible, view.strategy, route_name)
        selected = ordered[0] if ordered else None
        reason_codes: list[str] = []
        if selected is None:
            reason_codes.append("NO_ELIGIBLE_CANDIDATES")

        return SelectionResult(
            route_name=view.name,
            strategy=view.strategy,
            selected=selected,
            ordered_eligible=ordered,
            decisions=decisions,
            reason_codes=reason_codes,
        )

    def record_success(self, candidate: RouteCandidate) -> None:
        self._breakers.record_success(candidate.key())

    def record_failure(
        self, candidate: RouteCandidate, *, failure_threshold: int = 3
    ) -> CircuitState:
        return self._breakers.record_failure(
            candidate.key(), failure_threshold=failure_threshold
        )

    def circuit_snapshot(self) -> dict[str, dict[str, object]]:
        return self._breakers.snapshot()

    # --- internals ------------------------------------------------------------

    _rr_lock = threading.Lock()
    _rr_counters: dict[str, int] = {}

    def _order_eligible(
        self,
        eligible: list[RouteCandidate],
        strategy: RouteStrategy,
        route_name: str,
    ) -> list[RouteCandidate]:
        if not eligible:
            return []
        if strategy == RouteStrategy.PRIORITY:
            return sorted(
                eligible, key=lambda c: (c.priority, c.provider, c.model_name)
            )
        if strategy == RouteStrategy.WEIGHTED:
            # Weighted shuffle: pick without replacement by weight.
            remaining = list(eligible)
            ordered: list[RouteCandidate] = []
            while remaining:
                total = sum(max(1, c.weight) for c in remaining)
                pick = self._rng.uniform(0, total)
                acc = 0.0
                chosen_idx = 0
                for i, c in enumerate(remaining):
                    acc += max(1, c.weight)
                    if pick <= acc:
                        chosen_idx = i
                        break
                ordered.append(remaining.pop(chosen_idx))
            return ordered
        # ROUND_ROBIN
        with self._rr_lock:
            idx = self._rr_counters.get(route_name, 0) % len(eligible)
            self._rr_counters[route_name] = idx + 1
        return list(eligible[idx:]) + list(eligible[:idx])

    def _require_row(self, name: str) -> GatewayRouteProfile:
        row = (
            self._db.query(GatewayRouteProfile)
            .filter(GatewayRouteProfile.name == name.strip())
            .first()
        )
        if row is None:
            raise RoutingError("ROUTE_NOT_FOUND", f"route not found: {name}")
        return row

    @staticmethod
    def _parse_candidates(
        candidates: list[dict[str, Any]] | list[RouteCandidate],
    ) -> list[RouteCandidate]:
        out: list[RouteCandidate] = []
        for raw in candidates:
            if isinstance(raw, RouteCandidate):
                cand = raw
            else:
                cand = RouteCandidate.from_dict(dict(raw))
            if cand.provider and cand.model_name:
                out.append(cand)
        return out

    @staticmethod
    def _strategy(value: str | RouteStrategy) -> RouteStrategy:
        if isinstance(value, RouteStrategy):
            return value
        key = str(value or "").strip().upper()
        try:
            return RouteStrategy(key)
        except ValueError as exc:
            raise RoutingError(
                "INVALID_STRATEGY", f"unknown strategy: {value}"
            ) from exc

    @staticmethod
    def _status(value: str | RouteStatus) -> RouteStatus:
        if isinstance(value, RouteStatus):
            return value
        key = str(value or "").strip().upper()
        try:
            return RouteStatus(key)
        except ValueError as exc:
            raise RoutingError("INVALID_STATUS", f"unknown status: {value}") from exc

    @staticmethod
    def _to_view(row: GatewayRouteProfile) -> RouteProfileView:
        raw_cands = row.candidates or []
        candidates = [
            RouteCandidate.from_dict(c) if isinstance(c, dict) else c for c in raw_cands
        ]
        return RouteProfileView(
            id=row.id,
            name=row.name,
            strategy=RouteStrategy(str(row.strategy).upper()),
            status=RouteStatus(str(row.status).upper()),
            required_residency=row.required_residency,
            candidates=candidates,
            circuit_failure_threshold=int(row.circuit_failure_threshold or 3),
            circuit_recovery_seconds=int(row.circuit_recovery_seconds or 30),
            metadata=dict(row.metadata_ or {}),
        )
