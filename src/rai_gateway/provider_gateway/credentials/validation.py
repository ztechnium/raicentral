"""Allowlists for provider credential references and upstream URLs."""

from __future__ import annotations

import re

from rai_gateway.provider_gateway.credentials.domain import SecretBackend
from rai_gateway.provider_gateway.production.upstream_guard import (
    validate_upstream_url,
)

_ENV_REF = re.compile(r"^[A-Z][A-Z0-9_]{2,127}$")
_DENIED_ENV = frozenset(
    {
        "PATH",
        "HOME",
        "PWD",
        "DATABASE_URL",
        "REDIS_URL",
        "JWT_SECRET_KEY",
        "ADMIN_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "LLM_PROVIDER_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "AZURE_OPENAI_API_KEY",
    }
)
_ENV_PREFIX = "RAI_"


class CredentialValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_secret_reference(backend: str, secret_reference: str) -> str:
    ref = (secret_reference or "").strip()
    if not ref:
        raise CredentialValidationError(
            "INVALID_SECRET_REFERENCE", "secret_reference is required"
        )
    if any(ch in ref for ch in ("/", "\\", ":", " ", "..")):
        raise CredentialValidationError(
            "INVALID_SECRET_REFERENCE",
            "secret_reference must be an allowlisted name, not a path or URL",
        )
    backend_name = (backend or "").strip().upper()
    if backend_name != SecretBackend.ENVIRONMENT.value:
        raise CredentialValidationError(
            "UNSUPPORTED_SECRET_BACKEND",
            f"secret backend {backend_name!r} is not available in this deployment",
        )
    if not _ENV_REF.match(ref) or ref in _DENIED_ENV or not ref.startswith(_ENV_PREFIX):
        raise CredentialValidationError(
            "INVALID_SECRET_REFERENCE",
            "ENVIRONMENT secret_reference must be an allowlisted RAI_* variable name",
        )
    return ref


def validate_base_url_override(url: str | None) -> str | None:
    if url is None or not str(url).strip():
        return None
    try:
        return validate_upstream_url(str(url).strip()).url
    except Exception as exc:
        raise CredentialValidationError(
            "INVALID_BASE_URL",
            "base_url_override is not an allowed upstream destination",
        ) from exc


def mask_secret_reference(reference: str | None) -> str | None:
    if not reference:
        return None
    if len(reference) <= 4:
        return "****"
    return f"{reference[:3]}…{reference[-2:]}"
