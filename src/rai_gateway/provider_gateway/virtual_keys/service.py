"""Virtual key CRUD, auth, scope, and concurrent RPM/TPM budgets (RAI-WP20)."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.models.gateway_virtual_keys import (
    GatewayVirtualKey,
    GatewayVirtualKeyUsageWindow,
)
from rai_gateway.models.identity import AgentRuntimeIdentity
from rai_gateway.models.registry import ModelResource
from rai_gateway.provider_gateway.credentials.domain import normalize_provider_name
from rai_gateway.provider_gateway.model_management.service import KNOWN_PROVIDERS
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


# ``last_used_at`` is informational; it is stored at this resolution.
LAST_USED_RESOLUTION = timedelta(seconds=30)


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


_METADATA_ALLOWLIST = frozenset(
    {"description", "owner", "purpose", "environment_label"}
)
_SECRETISH = re.compile(
    r"(secret|token|password|authorization|api[_-]?key|sk-|rai_vk_)", re.I
)
MAX_RPM = 10_000
MAX_TPM = 10_000_000
MAX_BUDGET_TOKENS = 100_000_000


def _normalize_list(values: list[str] | None, *, providers: bool = False) -> list[str]:
    out: list[str] = []
    for raw in values or []:
        item = str(raw or "").strip()
        if providers:
            item = normalize_provider_name(item) if item else ""
        else:
            item = item.lower() if item else ""
        if item and item not in out:
            out.append(item)
    return out


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in dict(metadata or {}).items():
        name = str(key or "").strip()
        if name not in _METADATA_ALLOWLIST:
            raise VirtualKeyError(
                "INVALID_METADATA",
                f"metadata key '{name}' is not allowed",
            )
        if not isinstance(value, (str, int, float, bool)) and value is not None:
            raise VirtualKeyError("INVALID_METADATA", "metadata values must be scalars")
        text = "" if value is None else str(value)
        if _SECRETISH.search(name) or _SECRETISH.search(text):
            raise VirtualKeyError(
                "INVALID_METADATA", "metadata must not contain secrets"
            )
        if len(text) > 256:
            raise VirtualKeyError("INVALID_METADATA", "metadata value is too long")
        clean[name] = value
    return clean


def _validate_limit(value: int | None, *, name: str, ceiling: int, code: str) -> None:
    if value is None:
        return
    if value < 1:
        raise VirtualKeyError(code, f"{name} must be >= 1 when set")
    if value > ceiling:
        raise VirtualKeyError(code, f"{name} exceeds the maximum of {ceiling}")


def _tenant_matches(row_tenant: UUID | None, tenant_id: UUID | None) -> bool:
    if tenant_id is None:
        return True
    if row_tenant is None:
        from rai_gateway.core.config import settings

        return (settings.tenancy_mode or "single").lower() != "multi"
    return str(row_tenant) == str(tenant_id)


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
        tenant_id: UUID | None = None,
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
        environments = _normalize_list(allowed_environments)
        providers = _normalize_list(allowed_providers, providers=True)
        models = _normalize_list(allowed_models)
        self._validate_catalog_scope(providers, models)
        identity_environment = (identity.environment or "").strip().lower()
        if (
            identity_environment
            and environments
            and identity_environment not in environments
        ):
            raise VirtualKeyError(
                "IDENTITY_ENVIRONMENT_MISMATCH",
                "allowed_environments must include the runtime identity environment",
            )
        _validate_limit(
            rpm_limit, name="rpm_limit", ceiling=MAX_RPM, code="INVALID_RPM"
        )
        _validate_limit(
            tpm_limit, name="tpm_limit", ceiling=MAX_TPM, code="INVALID_TPM"
        )
        _validate_limit(
            budget_token_limit,
            name="budget_token_limit",
            ceiling=MAX_BUDGET_TOKENS,
            code="INVALID_BUDGET",
        )
        expiry = _as_utc(expires_at)
        if expiry is not None and expiry <= _utcnow():
            raise VirtualKeyError("INVALID_EXPIRY", "expires_at must be in the future")
        prefix = f"{VIRTUAL_KEY_PREFIX}{secrets.token_hex(8)}"
        plaintext = f"{prefix}.{secrets.token_urlsafe(32)}"
        row = GatewayVirtualKey(
            name=label,
            key_prefix=prefix,
            key_hash=_sha256_hex(plaintext),
            runtime_identity_id=runtime_identity_id,
            tenant_id=tenant_id,
            status=VirtualKeyStatus.ACTIVE.value,
            allowed_providers=providers,
            allowed_models=models,
            allowed_environments=environments,
            rpm_limit=rpm_limit,
            tpm_limit=tpm_limit,
            budget_token_limit=budget_token_limit,
            budget_window_seconds=max(60, int(budget_window_seconds or 3600)),
            expires_at=expiry,
            metadata_=_sanitize_metadata(metadata),
            created_by=created_by,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return IssuedVirtualKey(view=self._to_view(row), plaintext_secret=plaintext)

    def list_keys(
        self,
        *,
        runtime_identity_id: UUID | None = None,
        tenant_id: UUID | None = None,
        status: str | None = None,
        provider: str | None = None,
        search: str | None = None,
    ) -> list[VirtualKeyView]:
        q = self._db.query(GatewayVirtualKey)
        if runtime_identity_id is not None:
            q = q.filter(GatewayVirtualKey.runtime_identity_id == runtime_identity_id)
        if tenant_id is not None:
            from rai_gateway.core.config import settings

            if (settings.tenancy_mode or "single").lower() == "multi":
                q = q.filter(GatewayVirtualKey.tenant_id == tenant_id)
            else:
                q = q.filter(
                    (GatewayVirtualKey.tenant_id == tenant_id)
                    | (GatewayVirtualKey.tenant_id.is_(None))
                )
        if status:
            q = q.filter(GatewayVirtualKey.status == status.strip().upper())
        rows = q.order_by(GatewayVirtualKey.created_at.desc()).all()
        views = [self._to_view(r) for r in rows]
        if provider:
            wanted = normalize_provider_name(provider)
            views = [
                v
                for v in views
                if not v.allowed_providers or wanted in set(v.allowed_providers)
            ]
        if search:
            needle = search.strip().lower()
            views = [
                v
                for v in views
                if needle in v.name.lower() or needle in v.key_prefix.lower()
            ]
        return views

    def get(self, key_id: UUID, *, tenant_id: UUID | None = None) -> VirtualKeyView:
        return self._to_view(self._require_row(key_id, tenant_id=tenant_id))

    def revoke(
        self,
        key_id: UUID,
        *,
        reason: str | None = None,
        revoked_by: str | None = None,
        tenant_id: UUID | None = None,
    ) -> VirtualKeyView:
        row = self._require_row(key_id, tenant_id=tenant_id)
        if row.status == VirtualKeyStatus.REVOKED.value:
            return self._to_view(row)
        row.status = VirtualKeyStatus.REVOKED.value
        row.revoked_at = _utcnow()
        row.revocation_reason = reason or "revoked"
        row.revoked_by = revoked_by
        self._db.commit()
        self._db.refresh(row)
        return self._to_view(row)

    # --- Auth / scope ---------------------------------------------------------

    def authenticate(self, plaintext_secret: str) -> VirtualKeyView | None:
        secret = (plaintext_secret or "").strip()
        if not looks_like_virtual_key(secret):
            return None
        digest = _sha256_hex(secret)
        row = (
            self._db.query(GatewayVirtualKey)
            .filter(GatewayVirtualKey.key_hash == digest)
            .first()
        )
        if row is None or not hmac.compare_digest(row.key_hash, digest):
            return None
        if row.status == VirtualKeyStatus.REVOKED.value:
            return None
        expiry = _as_utc(row.expires_at)
        if expiry and expiry <= _utcnow():
            if row.status != VirtualKeyStatus.EXPIRED.value:
                row.status = VirtualKeyStatus.EXPIRED.value
                self._db.commit()
            return None
        if row.status != VirtualKeyStatus.ACTIVE.value:
            return None
        now = _utcnow()
        last_used = _as_utc(row.last_used_at)
        # Informational only: a write per call would add a commit and a row lock that
        # parallel calls of the same key wait for.
        if last_used is None or now - last_used >= LAST_USED_RESOLUTION:
            row.last_used_at = now
            self._db.commit()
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
            wanted = normalize_provider_name(provider or "")
            allowed = {normalize_provider_name(p) for p in view.allowed_providers}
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

    def usage_snapshot(
        self, key_id: UUID, *, tenant_id: UUID | None = None
    ) -> dict[str, Any]:
        row = self._require_row(key_id, tenant_id=tenant_id)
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

    def _validate_catalog_scope(self, providers: list[str], models: list[str]) -> None:
        for provider in providers:
            if provider not in KNOWN_PROVIDERS:
                raise VirtualKeyError(
                    "UNKNOWN_PROVIDER", f"unknown provider '{provider}'"
                )
        if not models:
            return
        catalog: dict[str, set[str]] = {}
        for row in self._db.query(ModelResource).all():
            name = (row.model_name or "").strip().lower()
            if not name:
                continue
            catalog.setdefault(name, set()).add(
                normalize_provider_name(row.provider or "")
            )
        allowed_providers = set(providers)
        for model in models:
            model_providers = catalog.get(model)
            if not model_providers:
                raise VirtualKeyError("UNKNOWN_MODEL", f"unknown model '{model}'")
            if allowed_providers and not (model_providers & allowed_providers):
                raise VirtualKeyError(
                    "MODEL_PROVIDER_MISMATCH",
                    f"model '{model}' is not registered for the allowed providers",
                )

    def _require_row(
        self, key_id: UUID, *, tenant_id: UUID | None = None
    ) -> GatewayVirtualKey:
        row = (
            self._db.query(GatewayVirtualKey)
            .filter(GatewayVirtualKey.id == key_id)
            .first()
        )
        if row is None or not _tenant_matches(row.tenant_id, tenant_id):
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
            revoked_by=getattr(row, "revoked_by", None),
            last_used_at=row.last_used_at,
            metadata=dict(row.metadata_ or {}),
            created_by=row.created_by,
            created_at=row.created_at,
            tenant_id=getattr(row, "tenant_id", None),
        )
