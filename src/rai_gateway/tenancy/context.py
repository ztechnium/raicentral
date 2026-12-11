"""Process-local tenant binding for API requests, jobs, and workers."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Iterator, Optional
from uuid import UUID

_current_tenant_id: ContextVar[Optional[UUID]] = ContextVar(
    "rai_current_tenant_id", default=None
)
_current_tenant_slug: ContextVar[Optional[str]] = ContextVar(
    "rai_current_tenant_slug", default=None
)


def get_bound_tenant_id() -> Optional[UUID]:
    return _current_tenant_id.get()


def get_bound_tenant_slug() -> Optional[str]:
    return _current_tenant_slug.get()


def bind_tenant(*, tenant_id: UUID, tenant_slug: str) -> tuple[Token, Token]:
    """Bind tenant for the current task/request. Returns tokens for reset."""
    return (
        _current_tenant_id.set(tenant_id),
        _current_tenant_slug.set(tenant_slug),
    )


def reset_tenant(tokens: tuple[Token, Token] | None) -> None:
    if not tokens:
        return
    id_token, slug_token = tokens
    _current_tenant_id.reset(id_token)
    _current_tenant_slug.reset(slug_token)


@contextmanager
def tenant_scope(*, tenant_id: UUID, tenant_slug: str) -> Iterator[None]:
    tokens = bind_tenant(tenant_id=tenant_id, tenant_slug=tenant_slug)
    try:
        yield
    finally:
        reset_tenant(tokens)


def require_bound_tenant_id() -> UUID:
    tenant_id = get_bound_tenant_id()
    if tenant_id is None:
        raise RuntimeError("Tenant context is not bound")
    return tenant_id
