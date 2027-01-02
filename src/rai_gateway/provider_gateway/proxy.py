"""Provider proxy core: govern first, then forward provider-native traffic.

Pipeline::

    ProxyRequest -> adapter (governance metadata only) -> RuntimeGateway
        -> DENY / REQUIRE_APPROVAL  => gateway error, NO upstream call
        -> ALLOW                    => UpstreamTransport (gateway credentials)
                                       -> provider-native response
                                       -> receipt finalized from the real outcome

Transport (this module) never contains policy logic; policy lives behind
``RuntimeGateway``.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Any

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from rai_gateway.core.config import settings
from rai_gateway.core.deferred import DeferredWriter
from rai_gateway.core.observability import generate_trace_id
from rai_gateway.core.tenant_scope import current_scope, session_tenant_id, set_scope
from rai_gateway.models.registry import ModelResource
from rai_gateway.provider_gateway import errors
from rai_gateway.provider_gateway.adapters.base import ProviderProtocolAdapter
from rai_gateway.provider_gateway.auth import (
    CredentialResolveContext,
    ProviderCredentialResolver,
    ProviderCredentialUnavailable,
    SettingsCredentialResolver,
    extract_runtime_secret,
)
from rai_gateway.provider_gateway.credentials.ownership import (
    ProviderCredentialScopeDenied,
)
from rai_gateway.provider_gateway.domain import (
    ProviderCredential,
    ProxyRequest,
    ProxyResponse,
    UsageInfo,
)
from rai_gateway.provider_gateway.metering import build_execution_metadata
from rai_gateway.provider_gateway.streaming import (
    StreamCancel,
    StreamLifecycle,
    StreamLifecyclePhase,
    relay_stream,
)
from rai_gateway.provider_gateway.transport import UpstreamTransport
from rai_gateway.runtime_enforcement.domain import (
    MODEL_PROVIDER_INTEGRATION,
    ExecutionStatus,
)
from rai_gateway.runtime_enforcement.gateway import RuntimeGateway
from rai_gateway.runtime_enforcement.gateway_action import (
    GatewayAction,
    GatewayDecision,
    GatewayEnforcementMode,
)

logger = logging.getLogger(__name__)

SessionScope = Callable[[], AbstractContextManager[Session]]
ROUTE_HEADER = "x-rai-route"


def _route_header(request: ProxyRequest) -> str | None:
    headers = {k.lower(): v for k, v in request.headers.items()}
    raw = headers.get(ROUTE_HEADER)
    if not raw:
        return None
    name = str(raw).strip()
    return name or None


# The session the caller authenticated in. Its tenant applies to the others we open.
_request_session: ContextVar[Session | None] = ContextVar(
    "provider_gateway_request_session", default=None
)


@contextmanager
def default_session_scope():
    from rai_gateway.core.database import SessionLocal

    session = SessionLocal()
    request_session = _request_session.get()
    if request_session is not None:
        set_scope(session, current_scope(request_session))
    try:
        yield session
    finally:
        session.close()


def resolve_model_id(db: Session, provider: str | None, model: str | None):
    """Map provider-native model names onto the registered ModelResource."""
    if not provider or not model:
        return None
    from uuid import UUID

    from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
    from rai_gateway.provider_gateway.production.policy_cache import shared_policy_cache

    tid = session_tenant_id(db)
    cache_key = f"{provider.lower()}:{model.lower()}"
    cached = shared_policy_cache.get(
        PolicyCacheNamespace.MODEL_CATALOG, cache_key, tenant_id=tid
    )
    if cached is not None:
        raw_id = cached.payload.get("model_id")
        return UUID(raw_id) if raw_id else None

    rows = (
        db.query(
            ModelResource.id,
            ModelResource.model_name,
            ModelResource.deployment_reference,
        )
        .filter(ModelResource.status == "ACTIVE")
        .filter(ModelResource.provider.ilike(provider))
        .all()
    )
    wanted = model.lower()
    resolved = None
    for row in rows:
        if (row.model_name or "").lower() == wanted:
            resolved = row.id
            break
    if resolved is None:
        for row in rows:
            if (row.deployment_reference or "").lower() == wanted:
                resolved = row.id
                break
    shared_policy_cache.put(
        PolicyCacheNamespace.MODEL_CATALOG,
        cache_key,
        {"model_id": str(resolved) if resolved else None},
        ttl_seconds=60.0,
        tenant_id=tid,
    )
    return resolved


class AdapterRegistry:
    def __init__(self, adapters: list[ProviderProtocolAdapter] | None = None) -> None:
        self._adapters = list(adapters or [])

    def register(self, adapter: ProviderProtocolAdapter) -> None:
        self._adapters.append(adapter)

    def resolve(self, request: ProxyRequest) -> ProviderProtocolAdapter | None:
        for adapter in self._adapters:
            if adapter.matches_request(request):
                return adapter
        return None


def _release_stream_slot(stream_slot: tuple[str | None, str] | None) -> None:
    if stream_slot is None:
        return
    from rai_gateway.provider_gateway.production.limits import gateway_limits

    runtime_key, provider = stream_slot
    gateway_limits.release_stream(runtime_key=runtime_key, provider=provider)


def error_response(
    exc: errors.ProviderGatewayError, *, receipt_id: str | None = None
) -> ProxyResponse:
    return ProxyResponse(
        status_code=exc.status_code,
        headers={"content-type": "application/json", **exc.headers},
        body=json.dumps(exc.body()).encode("utf-8"),
        gateway_generated=True,
        receipt_id=receipt_id or exc.rai.get("receipt_id"),
    )


class ProviderProxy:
    def __init__(
        self,
        adapters: AdapterRegistry,
        *,
        transport: UpstreamTransport | None = None,
        credentials: ProviderCredentialResolver | None = None,
        mode: GatewayEnforcementMode | str | None = None,
        session_scope: SessionScope | None = None,
        max_body_bytes: int | None = None,
        deferred: DeferredWriter | None = None,
    ) -> None:
        """``deferred`` writes evidence after the response instead of before it."""
        self._adapters = adapters
        self._transport = transport or UpstreamTransport()
        self._credentials = credentials or SettingsCredentialResolver()
        self._mode = mode
        self._session_scope = session_scope or default_session_scope
        self._max_body = max_body_bytes or settings.provider_gateway_max_body_bytes
        # receipt_id -> [(content_type, evaluation, blocked)] awaiting trajectory recording
        self._pending_evals: dict[Any, list[tuple[str, dict[str, Any], bool]]] = {}
        # receipt_id -> [(direction, outcome, enforced)] awaiting trajectory recording
        self._pending_guardrails: dict[Any, list[tuple[str, Any, bool]]] = {}
        self._bg_tasks: set[Any] = set()
        self._deferred = deferred

    async def handle(self, request: ProxyRequest, *, db: Session) -> ProxyResponse:
        _request_session.set(db)
        try:
            route_name = _route_header(request)
            if route_name:
                return await self._handle_routed(route_name, request, db)
            return await self._handle(request, db)
        except errors.ProviderGatewayError as exc:
            return error_response(exc)

    async def _handle_routed(
        self, route_name: str, request: ProxyRequest, db: Session
    ) -> ProxyResponse:
        """Policy-checked load-balanced routing with circuit-aware fallback."""
        from rai_gateway.provider_gateway.routing.apply import apply_candidate
        from rai_gateway.provider_gateway.routing.circuit_breaker import (
            circuit_breakers,
        )
        from rai_gateway.provider_gateway.routing.service import (
            RoutingError,
            RoutingService,
        )

        routing = RoutingService(db)
        try:
            profile = routing.get_profile(route_name)
        except RoutingError as exc:
            raise errors.ProviderGatewayError(
                404 if exc.code == "ROUTE_NOT_FOUND" else 400,
                exc.code,
                exc.message,
            ) from exc

        tried: set[str] = set()
        last_error: errors.ProviderGatewayError | None = None
        last_response: ProxyResponse | None = None

        while True:
            try:
                selection = routing.select(route_name, exclude_keys=tried)
            except RoutingError as exc:
                raise errors.ProviderGatewayError(400, exc.code, exc.message) from exc

            if selection.selected is None:
                if last_response is not None:
                    return last_response
                if last_error is not None:
                    raise last_error
                raise errors.ProviderGatewayError(
                    503,
                    "NO_ELIGIBLE_CANDIDATES",
                    f"No policy-allowed candidates for route '{route_name}'",
                    rai={"route": route_name, "decisions": selection.to_dict()},
                )

            candidate = selection.selected
            tried.add(candidate.key())
            if not circuit_breakers.allow_request(
                candidate.key(),
                failure_threshold=profile.circuit_failure_threshold,
                recovery_seconds=float(profile.circuit_recovery_seconds),
            ):
                continue

            has_fallback = len(selection.ordered_eligible) > 1
            routed_request = apply_candidate(request, candidate)
            try:
                response = await self._handle(
                    routed_request,
                    db,
                    max_retries=0 if has_fallback else None,
                )
            except errors.ProviderGatewayError as exc:
                # Auth / approval must not be silently bypassed via fallback.
                if exc.status_code in {401} or exc.code in {"APPROVAL_REQUIRED"}:
                    raise
                if exc.status_code == 409:
                    raise
                # Blocked content stays blocked: another provider is not a way around it.
                if exc.code in {
                    "CONTENT_POLICY_DENIED",
                    "GUARDRAIL_DENIED",
                    "GUARDRAIL_UNAVAILABLE",
                }:
                    raise
                # Policy DENY: skip candidate without opening the circuit.
                if exc.code == "POLICY_DENIED":
                    last_error = exc
                    continue
                # Upstream / credential transport failures open the circuit.
                routing.record_failure(
                    candidate,
                    failure_threshold=profile.circuit_failure_threshold,
                )
                last_error = exc
                continue

            if not response.gateway_generated and (
                response.status_code in {429, 502, 503, 504}
                or response.status_code >= 500
            ):
                routing.record_failure(
                    candidate,
                    failure_threshold=profile.circuit_failure_threshold,
                )
                last_response = response
                continue

            if response.status_code < 500 and response.status_code != 429:
                routing.record_success(candidate)
            return response

    async def _handle(
        self,
        request: ProxyRequest,
        db: Session,
        *,
        max_retries: int | None = None,
    ) -> ProxyResponse:
        secret = extract_runtime_secret(request.headers)
        if not secret:
            raise errors.missing_identity()
        if len(request.body) > self._max_body:
            raise errors.body_too_large(self._max_body)

        adapter = self._adapters.resolve(request)
        if adapter is None:
            raise errors.no_adapter(request.path)

        auth_started = time.monotonic()
        (
            action,
            decision,
            vk_service,
            vk_reservation,
            policy_ms,
        ) = await run_in_threadpool(self._authorize, adapter, request, db, secret)
        auth_ms = max(0, int((time.monotonic() - auth_started) * 1000) - policy_ms)

        gc_started = time.monotonic()
        try:
            # Guardrails first: masked text is what Content Rules, the cache, evidence
            # and the provider all see.
            request = await self._enforce_input_guardrails(
                adapter, request, action, decision, policy_ms
            )
            await self._enforce_input_content(
                adapter, request, action, decision, policy_ms
            )
        except Exception:
            if vk_reservation is not None and vk_service is not None:
                vk_service.release_limits(vk_reservation)
            raise
        input_gc_ms = int((time.monotonic() - gc_started) * 1000)

        # RAI-WP22: modality validation before upstream / streaming.
        from rai_gateway.provider_gateway.multimodal import validate_modalities

        modality = validate_modalities(request.body)
        if not modality.allowed:
            if vk_reservation is not None and vk_service is not None:
                vk_service.release_limits(vk_reservation)
            raise errors.ProviderGatewayError(
                400,
                modality.code or "MODALITY_NOT_ALLOWED",
                modality.reason or "Disallowed multimodal content",
                rai={"modalities": modality.to_dict(), "receipt_id": _rid(decision)},
            )
        action.input_metadata = {
            **action.input_metadata,
            "modalities": list(modality.modalities),
        }

        streaming = adapter.is_streaming(request)
        runtime_key = secret[:16] if secret else None
        stream_slot = (runtime_key, adapter.provider_name) if streaming else None
        if streaming:
            from rai_gateway.provider_gateway.production.limits import gateway_limits

            slot = gateway_limits.acquire_stream(
                runtime_key=runtime_key, provider=adapter.provider_name
            )
            gateway_limits.raise_if_denied(slot)

        # RAI-WP21: exact/semantic response cache after ALLOW + policy fingerprint.
        if not streaming:
            cached = await self._try_response_cache(
                adapter,
                request,
                action,
                decision,
                db,
                policy_ms=policy_ms,
                auth_ms=auth_ms,
                guardrail_content_ms=input_gc_ms,
            )
            if cached is not None:
                if vk_reservation is not None and vk_service is not None:
                    actual_tokens = None
                    if cached.body:
                        usage = _usage_from_body(adapter, cached.body)
                        if usage is not None and usage.total_tokens is not None:
                            actual_tokens = float(usage.total_tokens)
                    await run_in_threadpool(
                        vk_service.settle_limits,
                        vk_reservation,
                        actual_tokens=actual_tokens,
                    )
                    vk_reservation = None
                return cached

        runtime_identity_id = None
        if decision.enforcement_result:
            runtime_identity_id = decision.enforcement_result.runtime_identity_id

        context = CredentialResolveContext(
            db=db,
            runtime_identity_id=runtime_identity_id,
            environment=action.environment,
            model=action.model,
        )
        try:
            credential = await run_in_threadpool(
                self._credentials.resolve, adapter.provider_name, context=context
            )
        except ProviderCredentialScopeDenied as exc:
            if vk_reservation is not None and vk_service is not None:
                vk_service.release_limits(vk_reservation)
            _release_stream_slot(stream_slot)
            raise errors.credential_scope_denied(exc.reason, decision=decision) from exc
        except ProviderCredentialUnavailable as exc:
            if vk_reservation is not None and vk_service is not None:
                vk_service.release_limits(vk_reservation)
            _release_stream_slot(stream_slot)
            raise errors.credential_unavailable(
                exc.provider, decision=decision
            ) from exc

        defer_stream_release = False
        defer_vk_settle = False
        try:
            response = await self._forward(
                adapter,
                request,
                credential,
                action,
                decision,
                db,
                policy_ms=policy_ms,
                auth_ms=auth_ms,
                guardrail_content_ms=input_gc_ms,
                runtime_key=runtime_key,
                streaming=streaming,
                vk_reservation=vk_reservation,
                vk_service=vk_service,
                max_retries=max_retries,
            )
            if streaming and response.stream is not None:
                defer_stream_release = True
                # VK settlement runs in stream on_done (RAI-WP22 usage settlement).
                defer_vk_settle = vk_reservation is not None
                if defer_vk_settle:
                    vk_reservation = None
            if (
                not streaming
                and response.body is not None
                and response.status_code < 400
                and not response.gateway_generated
            ):
                await run_in_threadpool(
                    self._store_response_cache,
                    adapter,
                    request,
                    action,
                    decision,
                    db,
                    response,
                )
            if (
                not defer_vk_settle
                and vk_reservation is not None
                and vk_service is not None
            ):
                actual_tokens = None
                if response.body and not response.gateway_generated:
                    usage = _usage_from_body(adapter, response.body)
                    if usage is not None and usage.total_tokens is not None:
                        actual_tokens = float(usage.total_tokens)
                if response.status_code >= 400:
                    vk_service.release_limits(vk_reservation)
                else:
                    await run_in_threadpool(
                        vk_service.settle_limits,
                        vk_reservation,
                        actual_tokens=actual_tokens,
                    )
                vk_reservation = None
            return response
        except Exception:
            if vk_reservation is not None and vk_service is not None:
                vk_service.release_limits(vk_reservation)
                vk_reservation = None
            raise
        finally:
            if streaming and not defer_stream_release:
                from rai_gateway.provider_gateway.production.limits import (
                    gateway_limits,
                )

                gateway_limits.release_stream(
                    runtime_key=runtime_key, provider=adapter.provider_name
                )

    def _authorize(
        self,
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        db: Session,
        secret: str,
    ) -> tuple[GatewayAction, GatewayDecision, Any, Any, int]:
        """Everything decided before the call (worker thread: it is all database work)."""
        action = self._build_action(adapter, request, db)

        # RAI-WP20: scoped virtual keys — scope + concurrent RPM/TPM before upstream.
        vk_reservation = None
        vk_service = None
        from rai_gateway.provider_gateway.virtual_keys.service import (
            VirtualKeyError,
            VirtualKeyService,
            looks_like_virtual_key,
        )

        if looks_like_virtual_key(secret):
            vk_service = VirtualKeyService(db)
            vk_view = vk_service.authenticate(secret)
            if vk_view is None:
                raise errors.ProviderGatewayError(
                    401,
                    "VIRTUAL_KEY_INVALID",
                    "Invalid or revoked virtual key",
                )
            scope = vk_service.check_scope(
                vk_view,
                provider=action.provider or adapter.provider_name,
                model=action.model,
                environment=action.environment,
            )
            if not scope.allowed:
                raise errors.ProviderGatewayError(
                    403,
                    scope.code or "VIRTUAL_KEY_SCOPE_DENIED",
                    scope.reason or "Virtual key scope denied",
                )
            estimated_tokens = float(
                (action.estimated_input_tokens or 0)
                + (action.estimated_output_tokens or 0)
            )
            try:
                vk_reservation = vk_service.reserve_limits(
                    vk_view,
                    request_units=1.0,
                    token_units=estimated_tokens,
                )
            except VirtualKeyError as exc:
                status = 403 if exc.code == "VIRTUAL_KEY_BUDGET_EXCEEDED" else 429
                raise errors.ProviderGatewayError(
                    status, exc.code, exc.message
                ) from exc

        policy_started = time.monotonic()
        gateway = RuntimeGateway(db, mode=self._mode)
        try:
            decision = gateway.authorize_for_execution(action, credential_secret=secret)
        except Exception:
            if vk_reservation is not None and vk_service is not None:
                vk_service.release_limits(vk_reservation)
            raise
        policy_ms = int((time.monotonic() - policy_started) * 1000)
        if not decision.allowed:
            if vk_reservation is not None and vk_service is not None:
                vk_service.release_limits(vk_reservation)
            from rai_gateway.provider_gateway.production.metrics import gateway_metrics

            gateway_metrics.record_request(
                policy_decision_ms=policy_ms,
                gateway_overhead_ms=policy_ms,
                error=True,
            )
            raise _with_receipt(errors.from_decision(decision), decision)
        return action, decision, vk_service, vk_reservation, policy_ms

    @staticmethod
    def _estimate_tokens(
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        action: GatewayAction,
    ) -> None:
        """Pre-call token estimate so TOKEN/COST budgets can be checked before the call.

        Input: ~4 characters per token of the prompt (request bytes when the adapter
        cannot read the prompt). Output is unknown before the call and is not reserved,
        unless PROVIDER_GATEWAY_RESERVE_MAX_OUTPUT_TOKENS is on (then the caller's
        max-output-tokens cap is reserved). The reservation is reconciled to the
        provider-reported usage afterwards, so the next call sees the real total.
        """
        from rai_gateway.provider_gateway.adapters.common import (
            load_json,
            max_output_tokens,
        )

        if action.estimated_input_tokens is None:
            try:
                prompt = adapter.extract_prompt_text(request) or ""
            except Exception:
                prompt = ""
            basis = len(prompt) if prompt else len(request.body)
            action.estimated_input_tokens = max(1, (basis + 3) // 4)
        if (
            action.estimated_output_tokens is None
            and settings.provider_gateway_reserve_max_output_tokens
        ):
            cap = max_output_tokens(load_json(request.body))
            if cap:
                action.estimated_output_tokens = cap

    def _build_action(
        self, adapter: ProviderProtocolAdapter, request: ProxyRequest, db: Session
    ) -> GatewayAction:
        action = adapter.extract_governance_action(request)
        self._estimate_tokens(adapter, request, action)
        digest = request.body_sha256()
        action.integration_type = MODEL_PROVIDER_INTEGRATION
        action.provider = action.provider or adapter.provider_name
        action.input_metadata = {
            **action.input_metadata,
            "body_sha256": digest,
            "body_bytes": len(request.body),
        }
        # Binds any approval to the exact request body without storing it.
        action.parameters = {
            **action.parameters,
            "body_sha256": digest,
            "stream": adapter.is_streaming(request),
            "operation": action.operation,
        }
        action.model_id = resolve_model_id(db, action.provider, action.model)
        action.correlation_id = action.correlation_id or (
            request.headers.get("x-request-id") or generate_trace_id()
        )
        return action

    async def _try_response_cache(
        self,
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        action: GatewayAction,
        decision: GatewayDecision,
        db: Session,
        *,
        policy_ms: int = 0,
        auth_ms: int = 0,
        guardrail_content_ms: int = 0,
    ) -> ProxyResponse | None:
        from rai_gateway.provider_gateway.caching.service import (
            GatewayCacheService,
            extract_cache_prompt_text,
        )
        from rai_gateway.provider_gateway.production.finops import (
            attach_finops_metadata,
            estimate_for_gateway_execution,
        )
        from rai_gateway.provider_gateway.production.metrics import gateway_metrics

        try:
            adapter_prompt = adapter.extract_prompt_text(request)
        except Exception:
            adapter_prompt = None
        prompt = extract_cache_prompt_text(request, adapter_prompt)
        cache = GatewayCacheService(db)
        hit = await run_in_threadpool(
            cache.lookup,
            request=request,
            action=action,
            decision=decision,
            prompt_text=prompt,
            streaming=False,
        )
        if hit is None:
            return None

        usage = _usage_from_body(adapter, hit.body)
        # The entry may be older than the current guardrail configuration.
        out_gc_started = time.monotonic()
        body, refused = await self._guard_output(hit.body, decision)
        out_gc_ms = int((time.monotonic() - out_gc_started) * 1000)
        pre_estimate = await run_in_threadpool(
            estimate_for_gateway_execution,
            db,
            provider=adapter.provider_name,
            model=action.model,
            request_bytes=len(request.body),
            streaming=False,
        )
        meta = build_execution_metadata(
            provider=adapter.provider_name,
            operation=action.operation,
            model=action.model,
            body_sha256=request.body_sha256(),
            request_bytes=len(request.body),
            streamed=False,
            upstream_status=hit.status_code,
            response_bytes=len(hit.body),
            outcome="completed",
            usage=usage,
        )
        meta["cache_hit"] = True
        meta["cache_mode"] = hit.mode.value
        meta = attach_finops_metadata(
            meta,
            model=action.model,
            request_bytes=len(request.body),
            streaming=False,
            usage=usage,
            succeeded=True,
            pre_estimate=pre_estimate,
            decision=decision,
        )
        fin_started = time.monotonic()
        await self._finalize(
            decision,
            succeeded=True,
            duration_ms=0,
            meta=meta,
            content=None
            if refused is not None
            else self._observed_content(adapter, request, action, body),
        )
        finalize_ms = int((time.monotonic() - fin_started) * 1000)
        gateway_metrics.record_request(
            policy_decision_ms=policy_ms,
            auth_ms=auth_ms,
            guardrail_content_ms=guardrail_content_ms + out_gc_ms,
            finalize_ms=finalize_ms,
            gateway_overhead_ms=max(
                0,
                policy_ms + auth_ms + guardrail_content_ms + out_gc_ms + finalize_ms,
            ),
            provider_latency_ms=0,
            error=False,
            streamed=False,
        )
        if refused is not None:
            raise refused
        # The same holds for Content Rules; an unchanged verdict comes from their cache.
        blocked = await self._enforce_output_content(adapter, body, decision)
        if blocked is not None:
            return blocked
        headers = adapter.sanitize_response_metadata(hit.response_headers())
        return ProxyResponse(
            status_code=hit.status_code,
            headers=headers,
            body=body,
            gateway_generated=True,
            receipt_id=_rid(decision),
        )

    def _store_response_cache(
        self,
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        action: GatewayAction,
        decision: GatewayDecision,
        db: Session,
        response: ProxyResponse,
    ) -> None:
        from rai_gateway.provider_gateway.caching.service import (
            GatewayCacheService,
            extract_cache_prompt_text,
        )

        try:
            adapter_prompt = adapter.extract_prompt_text(request)
        except Exception:
            adapter_prompt = None
        prompt = extract_cache_prompt_text(request, adapter_prompt)
        usage = _usage_from_body(adapter, response.body or b"")
        try:
            GatewayCacheService(db).store(
                request=request,
                action=action,
                decision=decision,
                prompt_text=prompt,
                status_code=response.status_code,
                headers=dict(response.headers or {}),
                body=response.body or b"",
                usage=usage.to_dict() if usage is not None else None,
                streaming=False,
            )
        except Exception:
            logger.exception("Failed to store gateway response cache entry")

    async def _forward(
        self,
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        credential: ProviderCredential,
        action: GatewayAction,
        decision: GatewayDecision,
        db: Session,
        policy_ms: int = 0,
        *,
        auth_ms: int = 0,
        guardrail_content_ms: int = 0,
        runtime_key: str | None = None,
        streaming: bool = False,
        vk_reservation: Any = None,
        vk_service: Any = None,
        max_retries: int | None = None,
    ) -> ProxyResponse:
        from rai_gateway.provider_gateway.production.finops import (
            attach_finops_metadata,
            estimate_for_gateway_execution,
        )
        from rai_gateway.provider_gateway.production.metrics import gateway_metrics
        from rai_gateway.provider_gateway.production.upstream_guard import (
            validate_upstream_url,
        )

        # Skip redundant pre-flight DNS when UpstreamTransport enforces address_blocked
        # at socket connection time via connection_guard.
        validated = await run_in_threadpool(
            lambda: validate_upstream_url(
                adapter.upstream_url(request, credential),
                check_dns=not self._transport.has_connection_guard,
            )
        )
        url = validated.url
        headers = adapter.upstream_headers(request, credential)
        params = dict(credential.query_params) or None
        if not streaming:
            streaming = adapter.is_streaming(request)
        stream_slot = (runtime_key, adapter.provider_name) if streaming else None
        started = time.monotonic()

        def prepare() -> Any:
            estimate = estimate_for_gateway_execution(
                db,
                provider=adapter.provider_name,
                model=action.model,
                request_bytes=len(request.body),
                streaming=streaming,
            )
            # Give the connection back to the pool: the provider may take minutes, and
            # one held per open call would starve every other request of the process.
            db.commit()
            return estimate

        pre_estimate = await run_in_threadpool(prepare)

        def meta(**kw: Any) -> dict[str, Any]:
            base = build_execution_metadata(
                provider=adapter.provider_name,
                operation=action.operation,
                model=action.model,
                body_sha256=request.body_sha256(),
                request_bytes=len(request.body),
                streamed=streaming,
                **kw,
            )
            if credential.credential_ref_id:
                base["provider_credential_ref_id"] = str(credential.credential_ref_id)
            return attach_finops_metadata(
                base,
                model=action.model,
                request_bytes=len(request.body),
                streaming=streaming,
                usage=kw.get("usage"),
                succeeded=kw.get("outcome") == "completed",
                pre_estimate=pre_estimate,
                decision=decision,
            )

        def elapsed() -> int:
            return int((time.monotonic() - started) * 1000)

        try:
            if not streaming:
                result = await self._transport.send(
                    request.method,
                    url,
                    headers,
                    request.body,
                    params,
                    max_retries=max_retries,
                )
                usage = _usage_from_body(adapter, result.body)
                ok = result.status_code < 400
                provider_ms = elapsed()
                body, refused = result.body, None
                out_gc_started = time.monotonic()
                if ok:
                    body, refused = await self._guard_output(result.body, decision)
                out_gc_ms = int((time.monotonic() - out_gc_started) * 1000)
                fin_started = time.monotonic()
                await self._finalize(
                    decision,
                    succeeded=ok,
                    duration_ms=provider_ms,
                    meta=meta(
                        upstream_status=result.status_code,
                        response_bytes=len(result.body),
                        outcome="completed" if ok else "upstream_error",
                        usage=usage if ok else None,
                    ),
                    content=self._observed_content(adapter, request, action, body)
                    if ok and refused is None
                    else None,
                )
                finalize_ms = int((time.monotonic() - fin_started) * 1000)
                gateway_metrics.record_request(
                    policy_decision_ms=policy_ms,
                    auth_ms=auth_ms,
                    guardrail_content_ms=guardrail_content_ms + out_gc_ms,
                    finalize_ms=finalize_ms,
                    gateway_overhead_ms=max(
                        0,
                        policy_ms
                        + auth_ms
                        + guardrail_content_ms
                        + out_gc_ms
                        + finalize_ms,
                    ),
                    provider_latency_ms=provider_ms,
                    error=not ok,
                    streamed=False,
                )
                if refused is not None:
                    raise refused
                if ok:
                    blocked = await self._enforce_output_content(
                        adapter, body, decision
                    )
                    if blocked is not None:
                        return blocked
                return ProxyResponse(
                    status_code=result.status_code,
                    headers=adapter.sanitize_response_metadata(result.headers),
                    body=body,
                    receipt_id=_rid(decision),
                )

            upstream = await self._transport.open_stream(
                request.method,
                url,
                headers,
                request.body,
                params,
                max_retries=max_retries,
            )
        except errors.ProviderGatewayError as exc:
            if exc.code.startswith("GUARDRAIL_"):
                raise  # the call itself succeeded and is already finalized
            await self._finalize(
                decision,
                succeeded=False,
                duration_ms=elapsed(),
                meta=meta(
                    upstream_status=None,
                    response_bytes=None,
                    outcome="transport_error",
                    usage=None,
                    error=exc.code,
                ),
            )
            raise _with_receipt(exc, decision) from exc
        except Exception as exc:  # never leave a receipt dangling in STARTED
            logger.exception("Unexpected provider proxy failure")
            await self._finalize(
                decision,
                succeeded=False,
                duration_ms=elapsed(),
                meta=meta(
                    upstream_status=None,
                    response_bytes=None,
                    outcome="gateway_error",
                    usage=None,
                    error=type(exc).__name__,
                ),
            )
            raise _with_receipt(
                errors.upstream_unreachable("Gateway failed while proxying"), decision
            ) from exc

        if upstream.status_code >= 400:
            # Upstream refused before streaming: relay the error body as-is.
            try:
                body = await upstream.aread()
            finally:
                await upstream.aclose()
            await self._finalize(
                decision,
                succeeded=False,
                duration_ms=elapsed(),
                meta=meta(
                    upstream_status=upstream.status_code,
                    response_bytes=len(body),
                    outcome="upstream_error",
                    usage=None,
                ),
            )
            return ProxyResponse(
                status_code=upstream.status_code,
                headers=adapter.sanitize_response_metadata(dict(upstream.headers)),
                body=body,
                receipt_id=_rid(decision),
            )

        collector = adapter.new_stream_usage_collector()
        stream_lifecycle = StreamLifecycle()
        stream_lifecycle.record(StreamLifecyclePhase.REQUEST_ACCEPTED)
        stream_cancel = StreamCancel()

        async def on_done(
            outcome: str,
            usage: UsageInfo | None,
            streamed: int,
            duration_ms: int,
            stream_meta: dict[str, object],
        ) -> None:
            try:
                completed = outcome == "completed"
                # RAI-WP22: settle available usage even on cancel (partial metering).
                settle_usage = usage if usage is not None and not usage.empty else None
                await self._finalize(
                    decision,
                    succeeded=completed,
                    duration_ms=duration_ms,
                    meta=meta(
                        upstream_status=upstream.status_code,
                        response_bytes=streamed,
                        outcome=outcome,
                        usage=settle_usage,
                        stream_lifecycle=dict(stream_meta),
                    ),
                    content=self._observed_content(
                        adapter, request, action, None, stream_text=collector.text()
                    )
                    if completed
                    else None,
                    execution_status=None
                    if completed
                    else (
                        ExecutionStatus.UNKNOWN.value
                        if outcome == "cancelled"
                        else ExecutionStatus.FAILED.value
                    ),
                )
                if vk_reservation is not None and vk_service is not None:
                    if outcome == "error" and settle_usage is None:
                        vk_service.release_limits(vk_reservation)
                    else:
                        actual_tokens = None
                        if (
                            settle_usage is not None
                            and settle_usage.total_tokens is not None
                        ):
                            actual_tokens = float(settle_usage.total_tokens)
                        await run_in_threadpool(
                            vk_service.settle_limits,
                            vk_reservation,
                            actual_tokens=actual_tokens,
                        )
            finally:
                _release_stream_slot(stream_slot)

        return ProxyResponse(
            status_code=upstream.status_code,
            headers=adapter.sanitize_response_metadata(dict(upstream.headers)),
            stream=relay_stream(
                upstream,
                collector,
                on_done,
                lifecycle=stream_lifecycle,
                cancel=stream_cancel,
            ),
            receipt_id=_rid(decision),
            stream_cancel=stream_cancel,
        )

    async def _finalize(
        self,
        decision: GatewayDecision,
        *,
        succeeded: bool,
        duration_ms: int,
        meta: dict[str, Any],
        execution_status: str | None = None,
        content: dict[str, Any] | None = None,
    ) -> None:
        if decision.receipt_id is None:
            return

        def settle() -> bool:
            with self._session_scope() as session:
                return RuntimeGateway(session, mode=self._mode).finalize_execution(
                    decision.receipt_id,
                    succeeded=succeeded,
                    duration_ms=duration_ms,
                    safe_result_metadata=meta,
                    execution_status=execution_status,
                    project=False,
                )

        def record(finalized: bool) -> None:
            trajectory_id = None
            if finalized:
                with self._session_scope() as session:
                    gateway = RuntimeGateway(session, mode=self._mode)
                    trajectory_id = gateway.project_execution(decision.receipt_id)
            if content and (content.get("prompt") or content.get("response")):
                _record_content(
                    decision.receipt_id, content, self._session_scope, trajectory_id
                )
            self._record_pending_evals(decision.receipt_id, trajectory_id)
            self._record_pending_guardrails(decision.receipt_id, trajectory_id)

        def work() -> None:
            # The receipt, cost and budgets are always settled before the response.
            finalized = settle()
            self._record(decision.receipt_id, lambda: record(finalized))

        try:
            await run_in_threadpool(work)
        except Exception:  # finalization failure must not corrupt the response
            logger.exception(
                "Failed to finalize gateway receipt %s", decision.receipt_id
            )
        if content and content.get("streamed") and content.get("response"):
            self._spawn_guardrail_observation(decision.receipt_id, content["response"])
        if content and (content.get("prompt") or content.get("response")):
            if self._content_cached_absent(decision):
                return
            mode = await self._content_mode(decision)
            if mode == "OBSERVE" or (mode == "ENFORCE" and content.get("streamed")):
                self._spawn_observation(decision.receipt_id, content)

    def _record(self, receipt_id: Any, job: Callable[[], None]) -> None:
        """Write derived records of a receipt: inline, deferred, or outbox worker."""
        mode = (settings.provider_gateway_evidence_projection_mode or "deferred_thread").lower()
        if mode == "outbox_worker":
            # Authoritative receipt & FinOps settlement are already committed;
            # derived trajectory/evidence projection is owned by an external worker.
            return
        if mode == "inline" or self._deferred is None:
            job()
        else:
            self._deferred.submit(receipt_id, job)

    # --- configurable guardrails ---------------------------------------------

    def _guardrails_cached_empty(self, decision: GatewayDecision) -> bool:
        if decision.ai_system_id is None:
            return False
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        cached = shared_policy_cache.get(
            PolicyCacheNamespace.GUARDRAIL_CONFIG,
            f"active:{decision.ai_system_id}",
            tenant_id=decision.tenant_id,
        )
        return bool(cached is not None and cached.payload.get("empty"))

    def _content_cached_absent(self, decision: GatewayDecision) -> bool:
        if decision.ai_system_id is None:
            return False
        from rai_gateway.core.ai_provider import try_load_ai_config
        from rai_gateway.provider_gateway.production.domain import PolicyCacheNamespace
        from rai_gateway.provider_gateway.production.policy_cache import (
            shared_policy_cache,
        )

        if try_load_ai_config() != (None, None):
            return False
        cached = shared_policy_cache.get(
            PolicyCacheNamespace.CONTENT_CONFIG,
            f"eval:{decision.ai_system_id}",
            tenant_id=decision.tenant_id,
        )
        return bool(cached is not None and cached.payload.get("absent"))

    def _scan_body(
        self, decision: GatewayDecision, body: bytes, *, response: bool
    ) -> tuple[bytes, Any]:
        """Run the enabled guardrails over a provider body (worker thread)."""
        from rai_gateway.guardrails.configuration import GuardrailConfigurationService
        from rai_gateway.guardrails.engine import scan_json_body

        with self._session_scope() as session:
            engine = GuardrailConfigurationService(session).engine(
                _ai_system_id(session, decision)
            )
        return scan_json_body(engine, body, response=response), engine.outcome

    def _queue_guardrails(
        self, decision: GatewayDecision, direction: str, outcome: Any
    ) -> None:
        if decision.receipt_id is not None and outcome.findings:
            self._pending_guardrails.setdefault(decision.receipt_id, []).append(
                (direction, outcome, True)
            )

    def _record_pending_guardrails(
        self, receipt_id: Any, trajectory_id: Any = None
    ) -> None:
        from rai_gateway.guardrails.evidence import record_outcomes

        pending = self._pending_guardrails.pop(receipt_id, None)
        if not pending:
            return
        try:
            with self._session_scope() as session:
                record_outcomes(
                    session, receipt_id, pending, trajectory_id=trajectory_id
                )
        except Exception:
            logger.exception("Failed to record guardrails for %s", receipt_id)

    async def _enforce_input_guardrails(
        self,
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        action: GatewayAction,
        decision: GatewayDecision,
        policy_ms: int,
    ) -> ProxyRequest:
        """Mask or block before anything reaches the provider. Fails closed."""
        if self._guardrails_cached_empty(decision):
            return request
        try:
            body, outcome = await run_in_threadpool(
                self._scan_body, decision, request.body, response=False
            )
        except Exception:
            logger.exception("Input guardrails failed for %s", decision.receipt_id)
            exc = _guardrail_unavailable()
        else:
            self._queue_guardrails(decision, "INPUT", outcome)
            if not outcome.blocked:
                return request if body is request.body else replace(request, body=body)
            exc = _guardrail_denied(outcome, "Prompt")
        await self._finalize(
            decision,
            succeeded=False,
            duration_ms=policy_ms,
            meta=build_execution_metadata(
                provider=adapter.provider_name,
                operation=action.operation,
                model=action.model,
                body_sha256=request.body_sha256(),
                request_bytes=len(request.body),
                upstream_status=None,
                response_bytes=None,
                streamed=False,
                outcome="guardrail_blocked",
                usage=None,
                error=exc.code,
            ),
        )
        raise _with_receipt(exc, decision)

    async def _guard_output(
        self, body: bytes, decision: GatewayDecision
    ) -> tuple[bytes, errors.ProviderGatewayError | None]:
        """Return the (masked) response body, or the error to raise instead."""
        if self._guardrails_cached_empty(decision):
            return body, None
        try:
            guarded, outcome = await run_in_threadpool(
                self._scan_body, decision, body, response=True
            )
        except Exception:
            logger.exception("Output guardrails failed for %s", decision.receipt_id)
            return b"", _with_receipt(_guardrail_unavailable(), decision)
        self._queue_guardrails(decision, "OUTPUT", outcome)
        if outcome.blocked:
            return b"", _with_receipt(_guardrail_denied(outcome, "Response"), decision)
        return guarded, None

    def _spawn_guardrail_observation(self, receipt_id: Any, text: str) -> None:
        """A streamed reply was already delivered, so it can only be recorded."""
        import asyncio

        from rai_gateway.guardrails.configuration import GuardrailConfigurationService
        from rai_gateway.guardrails.evidence import record_outcomes

        def work() -> None:
            try:
                with self._session_scope() as session:
                    engine = GuardrailConfigurationService(session).engine(
                        _receipt_system_id(session, receipt_id)
                    )
                    if not engine.enabled:
                        return
                    engine.text(text, "OUTPUT")
                    record_outcomes(
                        session, receipt_id, [("OUTPUT", engine.outcome, False)]
                    )
            except Exception:
                logger.exception("Guardrail observation failed for %s", receipt_id)

        task = asyncio.ensure_future(run_in_threadpool(work))
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def _record_pending_evals(self, receipt_id: Any, trajectory_id: Any = None) -> None:
        from rai_gateway.provider_gateway.content_gate import record_evaluations

        pending = self._pending_evals.pop(receipt_id, None)
        if not pending:
            return
        try:
            with self._session_scope() as session:
                record_evaluations(
                    session, receipt_id, pending, trajectory_id=trajectory_id
                )
        except Exception:
            logger.exception("Failed to record content evaluations for %s", receipt_id)

    def _spawn_observation(self, receipt_id: Any, content: dict[str, Any]) -> None:
        """OBSERVE: evaluate after the call is complete, off the response path."""
        import asyncio

        from rai_gateway.provider_gateway.content_gate import observe_content

        def work() -> None:
            try:
                with self._session_scope() as session:
                    observe_content(
                        session,
                        receipt_id,
                        prompt=content.get("prompt"),
                        response=content.get("response"),
                        streamed=bool(content.get("streamed")),
                    )
            except Exception:
                logger.exception("Content observation failed for %s", receipt_id)

        task = asyncio.ensure_future(run_in_threadpool(work))
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _content_mode(self, decision: GatewayDecision) -> str:
        from rai_gateway.provider_gateway.content_gate import (
            ENFORCE,
            OBSERVE,
            OFF,
            resolve_mode,
        )

        if decision.content_rule_mode is not None:
            raw = str(decision.content_rule_mode).upper()
            return raw if raw in {OFF, OBSERVE, ENFORCE} else ENFORCE
        if decision.receipt_id is None:
            return ENFORCE

        def work() -> str:
            with self._session_scope() as session:
                return resolve_mode(session, decision.receipt_id)

        return await run_in_threadpool(work)

    async def _content_gate(
        self, decision: GatewayDecision, text: str, content_type: str
    ) -> Any:
        from rai_gateway.provider_gateway.content_gate import (
            ContentGateResult,
            evaluate_content_gate,
        )

        if decision.receipt_id is None or not text:
            return ContentGateResult()

        def work() -> Any:
            with self._session_scope() as session:
                return evaluate_content_gate(
                    session,
                    decision.receipt_id,
                    text=text,
                    content_type=content_type,
                )

        return await run_in_threadpool(work)

    @staticmethod
    def _content_error(gate: Any, where: str) -> errors.ProviderGatewayError:
        if gate.blocked:
            return errors.ProviderGatewayError(
                403,
                "CONTENT_POLICY_DENIED",
                f"{where} blocked by a Content Rule",
                rai={"rule_ids": gate.rule_ids, "reasons": gate.reasons},
            )
        return errors.ProviderGatewayError(
            503,
            "CONTENT_EVALUATOR_UNAVAILABLE",
            "Content Rules could not be evaluated and this system is fail-closed",
        )

    async def _enforce_input_content(
        self,
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        action: GatewayAction,
        decision: GatewayDecision,
        policy_ms: int,
    ) -> None:
        """Block the call before it reaches the provider when a DENY rule matches."""
        prompt = adapter.extract_prompt_text(request)
        if not prompt or await self._content_mode(decision) != "ENFORCE":
            return
        if self._content_cached_absent(decision):
            return
        gate = await self._content_gate(decision, prompt, "INPUT")
        if gate.evaluation is not None:
            self._pending_evals.setdefault(decision.receipt_id, []).append(
                ("INPUT", gate.evaluation, gate.blocked)
            )
        if not (gate.blocked or gate.unavailable):
            return
        exc = self._content_error(gate, "Prompt")
        await self._finalize(
            decision,
            succeeded=False,
            duration_ms=policy_ms,
            meta=build_execution_metadata(
                provider=adapter.provider_name,
                operation=action.operation,
                model=action.model,
                body_sha256=request.body_sha256(),
                request_bytes=len(request.body),
                upstream_status=None,
                response_bytes=None,
                streamed=False,
                outcome="content_blocked",
                usage=None,
                error=exc.code,
            ),
        )
        raise _with_receipt(exc, decision)

    async def _enforce_output_content(
        self,
        adapter: ProviderProtocolAdapter,
        body: bytes,
        decision: GatewayDecision,
    ) -> ProxyResponse | None:
        """Withhold a non-streaming response that violates a DENY Content Rule."""
        try:
            parsed = json.loads(body) if body else None
            text = (
                adapter.extract_response_text(parsed)
                if isinstance(parsed, dict)
                else None
            )
        except Exception:
            return None
        if not text or await self._content_mode(decision) != "ENFORCE":
            return None
        if self._content_cached_absent(decision):
            return None
        gate = await self._content_gate(decision, text, "OUTPUT")
        if gate.evaluation is not None:
            self._pending_evals.setdefault(decision.receipt_id, []).append(
                ("OUTPUT", gate.evaluation, gate.blocked)
            )
            await run_in_threadpool(
                self._record,
                decision.receipt_id,
                lambda: self._record_pending_evals(decision.receipt_id),
            )
        if not (gate.blocked or gate.unavailable):
            return None
        return error_response(
            _with_receipt(self._content_error(gate, "Response"), decision)
        )

    @staticmethod
    def _observed_content(
        adapter: ProviderProtocolAdapter,
        request: ProxyRequest,
        action: GatewayAction,
        response_body: bytes | None,
        *,
        stream_text: str | None = None,
    ) -> dict[str, Any] | None:
        """Prompt/response text held in memory only; persisted per agent-version policy."""
        try:
            response = stream_text
            if response is None and response_body:
                parsed = json.loads(response_body)
                if isinstance(parsed, dict):
                    response = adapter.extract_response_text(parsed)
            prompt = adapter.extract_prompt_text(request)
        except Exception:
            return None
        if not prompt and not response:
            return None
        return {
            "prompt": prompt,
            "response": response,
            "model": action.model,
            "provider": adapter.provider_name,
            "streamed": stream_text is not None,
        }

    async def aclose(self) -> None:
        await self._transport.aclose()


def _record_content(
    receipt_id: Any,
    content: dict[str, Any],
    session_scope: Any,
    trajectory_id: Any = None,
) -> None:
    """Best effort: keep prompt/response evidence if the agent version opted in."""
    try:
        from rai_gateway.evidence.service import TrajectoryService

        with session_scope() as session:
            TrajectoryService(session).record_gateway_content(
                receipt_id,
                prompt=content.get("prompt"),
                response=content.get("response"),
                model=content.get("model"),
                provider=content.get("provider"),
                trajectory_id=trajectory_id,
            )
            # default_session_scope does not commit; without this the events roll back.
            session.commit()
    except Exception:
        logger.exception("Failed to record gateway content evidence for %s", receipt_id)


def _receipt_system_id(session: Session, receipt_id: Any) -> Any:
    from rai_gateway.models.runtime_enforcement import RuntimeEnforcementReceipt

    if receipt_id is None:
        return None
    return (
        session.query(RuntimeEnforcementReceipt.ai_system_id)
        .filter(RuntimeEnforcementReceipt.id == receipt_id)
        .scalar()
    )


def _ai_system_id(session: Session, decision: GatewayDecision) -> Any:
    return _receipt_system_id(session, decision.receipt_id)


def _guardrail_denied(outcome: Any, where: str) -> errors.ProviderGatewayError:
    return errors.ProviderGatewayError(
        403,
        "GUARDRAIL_DENIED",
        f"{where} blocked by guardrail: {', '.join(outcome.blocking_names)}",
        rai={"guardrails": outcome.template_keys},
    )


def _guardrail_unavailable() -> errors.ProviderGatewayError:
    return errors.ProviderGatewayError(
        503, "GUARDRAIL_UNAVAILABLE", "Guardrails could not be evaluated"
    )


def _rid(decision: GatewayDecision) -> str | None:
    return str(decision.receipt_id) if decision.receipt_id else None


def _with_receipt(
    exc: errors.ProviderGatewayError, decision: GatewayDecision
) -> errors.ProviderGatewayError:
    if decision.receipt_id and "receipt_id" not in exc.rai:
        exc.rai["receipt_id"] = str(decision.receipt_id)
    return exc


def _usage_from_body(adapter: ProviderProtocolAdapter, body: bytes) -> UsageInfo | None:
    try:
        parsed = json.loads(body) if body else None
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    try:
        return adapter.extract_usage(parsed)
    except Exception:
        return None
