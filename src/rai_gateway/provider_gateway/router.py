"""FastAPI routes for provider-compatible gateway mounts."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from rai_gateway.core.config import settings
from rai_gateway.core.database import get_db
from rai_gateway.core.deferred import gateway_writer
from rai_gateway.provider_gateway.adapters.registry import default_adapter_registry
from rai_gateway.provider_gateway.api import handle_provider_request
from rai_gateway.provider_gateway.auth import SettingsCredentialResolver
from rai_gateway.provider_gateway.caching.api import router as cache_router
from rai_gateway.provider_gateway.credentials.api import (
    router as provider_connections_router,
)
from rai_gateway.provider_gateway.credentials.isolated_resolver import (
    IsolatedProviderCredentialResolver,
)
from rai_gateway.provider_gateway.model_management.api import (
    router as model_catalog_router,
)
from rai_gateway.provider_gateway.production.api import router as production_router
from rai_gateway.provider_gateway.proxy import ProviderProxy
from rai_gateway.provider_gateway.routing.api import router as routing_router
from rai_gateway.provider_gateway.virtual_keys.api import (
    router as virtual_keys_router,
)

router = APIRouter(tags=["provider-gateway"])
router.include_router(production_router)
router.include_router(model_catalog_router)
router.include_router(routing_router)
router.include_router(virtual_keys_router)
router.include_router(provider_connections_router)
router.include_router(cache_router)

_proxy: ProviderProxy | None = None


def get_provider_proxy(db: Session | None = None) -> ProviderProxy:
    del db  # request sessions are passed on CredentialResolveContext, not stored
    global _proxy
    if _proxy is None:
        credentials = SettingsCredentialResolver()
        _proxy = ProviderProxy(
            default_adapter_registry(),
            mode=settings.gateway_enforcement_mode,
            credentials=credentials,
            deferred=gateway_writer
            if settings.provider_gateway_defer_evidence
            else None,
        )
    if settings.provider_gateway_isolated_credentials and not isinstance(
        _proxy._credentials, IsolatedProviderCredentialResolver
    ):
        # Fail closed: isolated mode never falls back to process-wide settings keys.
        _proxy._credentials = IsolatedProviderCredentialResolver(
            db=None,
            fallback=None,
            fail_closed_without_identity=True,
        )
    return _proxy


@router.api_route(
    "/providers/{provider_name}/{api_version}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    name="provider_compatible_proxy",
    # Catch-all proxy: document the contract in docs/developer/UNIFIED_AI_GATEWAY.md
    # rather than emitting one OpenAPI operation per HTTP method (duplicate op ids).
    include_in_schema=False,
)
async def provider_gateway_route(
    request: Request,
    provider_name: str,
    api_version: str,
    path: str,
    db: Session = Depends(get_db),
) -> Response:
    del provider_name, api_version, path
    return await handle_provider_request(request, proxy=get_provider_proxy(db), db=db)
