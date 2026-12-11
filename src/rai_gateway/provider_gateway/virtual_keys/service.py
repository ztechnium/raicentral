"""Virtual key CRUD, auth, scope, and concurrent RPM/TPM budgets (RAI-WP20)."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.models.gateway_virtual_keys import (
    GatewayVirtualKey,
    GatewayVirtualKeyUsageWindow,
)
from rai_gateway.models.identity import AgentRuntimeIdentity
from rai_gateway.provider_gateway.virtual_keys.domain import (
    RATE_WINDOW_SECONDS,
    VIRTUAL_KEY_PREFIX,
    IssuedVirtualKey,
    LimitReservation,
    ScopeCheckResult,
    UsageMetric,
    VirtualKeyStatus,
    VirtualKeyView,
)


class VirtualKeyError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def looks_like_virtual_key(secret: str | None) -> bool:
    if not secret:
        return False
    return secret.strip().startswith(VIRTUAL_KEY_PREFIX)


def _floor_window_start(now: datetime, window_seconds: int) -> datetime:
    epoch = int(now.timestamp())
    floored = epoch - (epoch % max(1, int(window_seconds)))
    return datetime.fromtimestamp(floored, tz=timezone.utc)


def _normalize_list(values: list[str] | None) -> list[str]:
    out: list[str] = []
    for raw in values or []:
        item = str(raw or "").strip()
        if item and item not in out:
            out.append(item)
    return out


class VirtualKeyService:
    def __init__(self, db: Session) -> None:
        self._db = db

    # --- CRUD -----------------------------------------------------------------

    def issue(
        self,
        *,
        name: str,
        runtime_identity_id: UUID,
        created_by: str | None = None,
        allowed_providers: list[str] | None = None,
        allowed_models: list[str] | None = None,
        allowed_environments: list[str] | None = None,
        rpm_limit: int | None = None,
        tpm_limit: int | None = None,
        budget_token_limit: int | None = None,
        budget_window_seconds: int = 3600,
        expires_at: datetime | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> IssuedVirtualKey:
        label = (name or "").strip()
        if not label:
            raise VirtualKeyError("INVALID_NAME", "virtual key name is required")
        identity = (
            self._db.query(AgentRuntimeIdentity)
            .filter(AgentRuntimeIdentity.id == runtime_identity_id)
            .first()
        )
        if identity is None:
            raise VirtualKeyError(
                "IDENTITY_NOT_FOUND",
                f"runtime identity not found: {runtime_identity_id}",
            )
        if identity.status != "ACTIVE":
            raise VirtualKeyError(
                "IDENTITY_INACTIVE",
                "cannot issue virtual key for non-active runtime identity",
            )
        if rpm_limit is not None and rpm_limit < 1:
            raise VirtualKeyError("INVALID_RPM", "rpm_limit must be >= 1 when set")
        if tpm_limit is not None and tpm_limit < 1:
            raise VirtualKeyError("INVALID_TPM", "tpm_limit must be >= 1 when set")
        if budget_token_limit is not None and budget_token_limit < 1:
            raise VirtualKeyError(
                "INVALID_BUDGET", "budget_token_limit must be >= 1 when set"
            )
        prefix = f"{VIRTUAL_KEY_PREFIX}{secrets.token_hex(8)}"
        plaintext = f"{prefix}.{secrets.token_urlsafe(32)}"
        row = GatewayVirtualKey(
            name=label,
            key_prefix=prefix,
            key_hash=_sha256_hex(plaintext),
            runtime_identity_id=runtime_identity_id,
            status=VirtualKeyStatus.ACTIVE.value,
            allowed_providers=_normalize_list(allowed_providers),
            allowed_models=_normalize_list(allowed_models),
            allowed_environments=_normalize_list(allowed_environments),
            rpm_limit=rpm_limit,
            tpm_limit=tpm_limit,
            budget_token_limit=budget_token_limit,
            budget_window_seconds=max(60, int(budget_window_seconds or 3600)),
            expires_at=expires_at,
            metadata_=dict(metadata or {}),
            created_by=created_by,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return IssuedVirtualKey(view=self._to_view(row), plaintext_secret=plaintext)

    def list_keys(
        self, *, runtime_identity_id: UUID | None = None
    ) -> list[VirtualKeyView]:
        q = self._db.query(GatewayVirtualKey)
        if runtime_identity_id is not None:
            q = q.filter(GatewayVirtualKey.runtime_identity_id == runtime_identity_id)
        rows = q.order_by(GatewayVirtualKey.created_at.desc()).all()
        return [self._to_view(r) for r in rows]

    def get(self, key_id: UUID) -> VirtualKeyView:
        return self._to_view(self._require_row(key_id))

    def revoke(
        self,
        key_id: UUID,
        *,
        reason: str | None = None,
        revoked_by: str | None = None,
    ) -> VirtualKeyView:
        row = self._require_row(key_id)
        if row.status == VirtualKeyStatus.REVOKED.value:
            return self._to_view(row)
        row.status = VirtualKeyStatus.REVOKED.value
        row.revoked_at = _utcnow()
        row.revocation_reason = reason or "revoked"
        meta = dict(row.metadata_ or {})
        if revoked_by:
            meta["revoked_by"] = revoked_by
        row.metadata_ = meta
        self._db.commit()
        self._db.refresh(row)
        return self._to_view(row)

    # --- Auth / scope ---------------------------------------------------------

    def authenticate(self, plaintext_secret: str) -> VirtualKeyView | None:
        secret = (plaintext_secret or "").strip()
        if not looks_like_virtual_key(secret):
            return None
        row = (
            self._db.query(GatewayVirtualKey)
            .filter(GatewayVirtualKey.key_hash == _sha256_hex(secret))
            .first()
        )
        if row is None:
            return None
        if row.status == VirtualKeyStatus.REVOKED.value:
            return None
        if row.expires_at and row.expires_at <= _utcnow():
            if row.status != VirtualKeyStatus.EXPIRED.value:
                row.status = VirtualKeyStatus.EXPIRED.value
                self._db.commit()
            return None
        if row.status != VirtualKeyStatus.ACTIVE.value:
            return None
        row.last_used_at = _utcnow()
        self._db.commit()
        self._db.refresh(row)
        return self._to_view(row)

    def check_scope(
        self,
        view: VirtualKeyView,
        *,
        provider: str | None = None,
        model: str | None = None,
        environment: str | None = None,
    ) -> ScopeCheckResult:
        if view.allowed_providers:
            wanted = (provider or "").strip().lower()
            allowed = {p.lower() for p in view.allowed_providers}
            if not wanted or wanted not in allowed:
                return ScopeCheckResult(
                    False,
                    f"provider '{provider}' is outside virtual key scope",
                    "VIRTUAL_KEY_SCOPE_DENIED",
                )
        if view.allowed_models:
            wanted = (model or "").strip().lower()
            allowed = {m.lower() for m in view.allowed_models}
            if not wanted or wanted not in allowed:
                return ScopeCheckResult(
                    False,
                    f"model '{model}' is outside virtual key scope",
                    "VIRTUAL_KEY_SCOPE_DENIED",
                )
        if view.allowed_environments:
            wanted = (environment or "").strip().lower()
            allowed = {e.lower() for e in view.allowed_environments}
            if not wanted or wanted not in allowed:
                return ScopeCheckResult(
                    False,
                    f"environment '{environment}' is outside virtual key scope",
                    "VIRTUAL_KEY_SCOPE_DENIED",
                )
        return ScopeCheckResult(True)

    # --- Concurrent limits ----------------------------------------------------

    def reserve_limits(
        self,
        view: VirtualKeyView,
        *,
        request_units: float = 1.0,
        token_units: float = 0.0,
    ) -> LimitReservation:
        """Atomically reserve RPM/TPM/budget capacity. Raises VirtualKeyError on exceed."""
        now = _utcnow()
        rate_start = _floor_window_start(now, RATE_WINDOW_SECONDS)
        budget_seconds = max(60, int(view.budget_window_seconds or 3600))
        budget_start = _floor_window_start(now, budget_seconds)

        reserved_requests = 0.0
        reserved_tokens = 0.0
        reserved_budget = 0.0

        if view.rpm_limit is not None and request_units > 0:
            self._reserve_metric(
                view.id,
                metric=UsageMetric.REQUESTS.value,
                window_start=rate_start,
                window_seconds=RATE_WINDOW_SECONDS,
                increment=float(request_units),
                limit=float(view.rpm_limit),
                exceed_code="VIRTUAL_KEY_RPM_EXCEEDED",
                exceed_message="virtual key RPM limit exceeded",
            )
            reserved_requests = float(request_units)

        if view.tpm_limit is not None and token_units > 0:
            self._reserve_metric(
                view.id,
                metric=UsageMetric.TOKENS.value,
                window_start=rate_start,
                window_seconds=RATE_WINDOW_SECONDS,
                increment=float(token_units),
                limit=float(view.tpm_limit),
                exceed_code="VIRTUAL_KEY_TPM_EXCEEDED",
                exceed_message="virtual key TPM limit exceeded",
            )
            reserved_tokens = float(token_units)

        if view.budget_token_limit is not None and token_units > 0:
            self._reserve_metric(
                view.id,
                metric=UsageMetric.BUDGET_TOKENS.value,
                window_start=budget_start,
                window_seconds=budget_seconds,
                increment=float(token_units),
                limit=float(view.budget_token_limit),
                exceed_code="VIRTUAL_KEY_BUDGET_EXCEEDED",
                exceed_message="virtual key token budget exceeded",
            )
            reserved_budget = float(token_units)

        self._db.commit()
        return LimitReservation(
            virtual_key_id=view.id,
            request_units=reserved_requests,
            token_units=reserved_tokens,
            budget_units=reserved_budget,
            rate_window_start=rate_start,
            budget_window_start=budget_start,
            budget_window_seconds=budget_seconds,
        )

    def settle_limits(
        self,
        reservation: LimitReservation,
        *,
        actual_tokens: float | None = None,
    ) -> None:
        """Commit reserved request units; reconcile token reservations to actual usage."""
        if reservation.request_units > 0 and reservation.rate_window_start is not None:
            self._commit_reserved(
                reservation.virtual_key_id,
                metric=UsageMetric.REQUESTS.value,
                window_start=reservation.rate_window_start,
                window_seconds=RATE_WINDOW_SECONDS,
                reserved=reservation.request_units,
                actual=reservation.request_units,
            )
        if reservation.token_units > 0 and reservation.rate_window_start is not None:
            settled = (
                float(actual_tokens)
                if actual_tokens is not None
                else reservation.token_units
            )
            self._commit_reserved(
                reservation.virtual_key_id,
                metric=UsageMetric.TOKENS.value,
                window_start=reservation.rate_window_start,
                window_seconds=RATE_WINDOW_SECONDS,
                reserved=reservation.token_units,
                actual=settled,
            )
        if reservation.budget_units > 0 and reservation.budget_window_start is not None:
            settled = (
                float(actual_tokens)
                if actual_tokens is not None
                else reservation.budget_units
            )
            self._commit_reserved(
                reservation.virtual_key_id,
                metric=UsageMetric.BUDGET_TOKENS.value,
                window_start=reservation.budget_window_start,
                window_seconds=reservation.budget_window_seconds,
                reserved=reservation.budget_units,
                actual=settled,
            )
        self._db.commit()

    def release_limits(self, reservation: LimitReservation) -> None:
        """Drop reservations without committing usage (deny / failure path)."""
        if reservation.request_units > 0 and reservation.rate_window_start is not None:
            self._release_reserved(
                reservation.virtual_key_id,
                metric=UsageMetric.REQUESTS.value,
                window_start=reservation.rate_window_start,
                window_seconds=RATE_WINDOW_SECONDS,
                amount=reservation.request_units,
            )
        if reservation.token_units > 0 and reservation.rate_window_start is not None:
            self._release_reserved(
                reservation.virtual_key_id,
                metric=UsageMetric.TOKENS.value,
                window_start=reservation.rate_window_start,
                window_seconds=RATE_WINDOW_SECONDS,
                amount=reservation.token_units,
            )
        if reservation.budget_units > 0 and reservation.budget_window_start is not None:
            self._release_reserved(
                reservation.virtual_key_id,
                metric=UsageMetric.BUDGET_TOKENS.value,
                window_start=reservation.budget_window_start,
                window_seconds=reservation.budget_window_seconds,
                amount=reservation.budget_units,
            )
        self._db.commit()

    def usage_snapshot(self, key_id: UUID) -> dict[str, Any]:
        row = self._require_row(key_id)
        now = _utcnow()
        rate_start = _floor_window_start(now, RATE_WINDOW_SECONDS)
        budget_seconds = max(60, int(row.budget_window_seconds or 3600))
        budget_start = _floor_window_start(now, budget_seconds)
        windows = (
            self._db.query(GatewayVirtualKeyUsageWindow)
            .filter(GatewayVirtualKeyUsageWindow.virtual_key_id == key_id)
            .all()
        )
        current: dict[str, Any] = {}
        for w in windows:
            if w.window_start == rate_start and w.window_seconds == RATE_WINDOW_SECONDS:
                current[w.metric.lower()] = {
                    "usage": float(w.usage_value or 0),
                    "reserved": float(w.reserved_value or 0),
                    "window_start": w.window_start.isoformat(),
                    "window_seconds": w.window_seconds,
                }
            if (
                w.metric == UsageMetric.BUDGET_TOKENS.value
                and w.window_start == budget_start
            ):
                current["budget_tokens"] = {
                    "usage": float(w.usage_value or 0),
                    "reserved": float(w.reserved_value or 0),
                    "window_start": w.window_start.isoformat(),
                    "window_seconds": w.window_seconds,
                }
        return {
            "virtual_key_id": str(key_id),
            "rpm_limit": row.rpm_limit,
            "tpm_limit": row.tpm_limit,
            "budget_token_limit": row.budget_token_limit,
            "current_window": current,
        }

    # --- Internals ------------------------------------------------------------

    def _reserve_metric(
        self,
        virtual_key_id: UUID,
        *,
        metric: str,
        window_start: datetime,
        window_seconds: int,
        increment: float,
        limit: float,
        exceed_code: str,
        exceed_message: str,
    ) -> None:
        window = self._lock_window(
            virtual_key_id,
            metric=metric,
            window_start=window_start,
            window_seconds=window_seconds,
        )
        usage = float(window.usage_value or 0.0)
        reserved = float(window.reserved_value or 0.0)
        projected = usage + reserved + float(increment)
        if projected > float(limit):
            raise VirtualKeyError(exceed_code, exceed_message)
        window.reserved_value = reserved + float(increment)
        self._db.flush()

    def _commit_reserved(
        self,
        virtual_key_id: UUID,
        *,
        metric: str,
        window_start: datetime,
        window_seconds: int,
        reserved: float,
        actual: float,
    ) -> None:
        window = self._lock_window(
            virtual_key_id,
            metric=metric,
            window_start=window_start,
            window_seconds=window_seconds,
        )
        window.reserved_value = max(
            0.0, float(window.reserved_value or 0.0) - float(reserved)
        )
        window.usage_value = float(window.usage_value or 0.0) + max(0.0, float(actual))
        self._db.flush()

    def _release_reserved(
        self,
        virtual_key_id: UUID,
        *,
        metric: str,
        window_start: datetime,
        window_seconds: int,
        amount: float,
    ) -> None:
        window = self._lock_window(
            virtual_key_id,
            metric=metric,
            window_start=window_start,
            window_seconds=window_seconds,
        )
        window.reserved_value = max(
            0.0, float(window.reserved_value or 0.0) - float(amount)
        )
        self._db.flush()

    def _lock_window(
        self,
        virtual_key_id: UUID,
        *,
        metric: str,
        window_start: datetime,
        window_seconds: int,
    ) -> GatewayVirtualKeyUsageWindow:
        window = (
            self._db.query(GatewayVirtualKeyUsageWindow)
            .filter(
                GatewayVirtualKeyUsageWindow.virtual_key_id == virtual_key_id,
                GatewayVirtualKeyUsageWindow.metric == metric,
                GatewayVirtualKeyUsageWindow.window_start == window_start,
                GatewayVirtualKeyUsageWindow.window_seconds == window_seconds,
            )
            .with_for_update()
            .first()
        )
        if window is not None:
            return window
        try:
            with self._db.begin_nested():
                window = GatewayVirtualKeyUsageWindow(
                    virtual_key_id=virtual_key_id,
                    metric=metric,
                    window_start=window_start,
                    window_seconds=window_seconds,
                    usage_value=0.0,
                    reserved_value=0.0,
                )
                self._db.add(window)
                self._db.flush()
        except Exception:
            window = (
                self._db.query(GatewayVirtualKeyUsageWindow)
                .filter(
                    GatewayVirtualKeyUsageWindow.virtual_key_id == virtual_key_id,
                    GatewayVirtualKeyUsageWindow.metric == metric,
                    GatewayVirtualKeyUsageWindow.window_start == window_start,
                    GatewayVirtualKeyUsageWindow.window_seconds == window_seconds,
                )
                .with_for_update()
                .first()
            )
            if window is None:
                raise
            return window
        return (
            self._db.query(GatewayVirtualKeyUsageWindow)
            .filter(GatewayVirtualKeyUsageWindow.id == window.id)
            .with_for_update()
            .first()
        )

    def _require_row(self, key_id: UUID) -> GatewayVirtualKey:
        row = (
            self._db.query(GatewayVirtualKey)
            .filter(GatewayVirtualKey.id == key_id)
            .first()
        )
        if row is None:
            raise VirtualKeyError(
                "VIRTUAL_KEY_NOT_FOUND", f"virtual key not found: {key_id}"
            )
        return row

    @staticmethod
    def _to_view(row: GatewayVirtualKey) -> VirtualKeyView:
        return VirtualKeyView(
            id=row.id,
            name=row.name,
            key_prefix=row.key_prefix,
            runtime_identity_id=row.runtime_identity_id,
            status=VirtualKeyStatus(row.status),
            allowed_providers=list(row.allowed_providers or []),
            allowed_models=list(row.allowed_models or []),
            allowed_environments=list(row.allowed_environments or []),
            rpm_limit=row.rpm_limit,
            tpm_limit=row.tpm_limit,
            budget_token_limit=row.budget_token_limit,
            budget_window_seconds=int(row.budget_window_seconds or 3600),
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            revocation_reason=row.revocation_reason,
            last_used_at=row.last_used_at,
            metadata=dict(row.metadata_ or {}),
            created_by=row.created_by,
            created_at=row.created_at,
        )
