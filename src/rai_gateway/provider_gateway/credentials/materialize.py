"""Turn credential refs + resolved secrets into transport :class:`ProviderCredential`."""

from __future__ import annotations

import json

from rai_gateway.core.config import settings
from rai_gateway.models.provider_credentials import ProviderCredentialRef
from rai_gateway.provider_gateway.credentials.aws import (
    AwsCredentialError,
    aws_credential_provider,
)
from rai_gateway.provider_gateway.credentials.domain import (
    ProviderCredentialType,
    normalize_provider_name,
)
from rai_gateway.provider_gateway.credentials.gcp_token import (
    GcpTokenError,
    gcp_token_provider,
)
from rai_gateway.provider_gateway.credentials.secret_resolver import (
    ResolvedProviderSecret,
)
from rai_gateway.provider_gateway.domain import ProviderCredential


def materialize_upstream_credential(
    ref: ProviderCredentialRef,
    secret: ResolvedProviderSecret,
) -> ProviderCredential:
    provider = normalize_provider_name(ref.provider)
    cred_type = ref.credential_type
    transport = dict(ref.transport_config or {})
    base_url = ref.base_url_override or transport.get("base_url")
    headers: dict[str, str] = {}
    query_params: dict[str, str] = {}
    signer = None
    region = transport.get("region") or settings.aws_region
    bedrock_url = (
        settings.bedrock_runtime_url
        or f"https://bedrock-runtime.{region}.amazonaws.com"
    )
    vertex_url = f"https://{settings.gcp_location}-aiplatform.googleapis.com/v1"
    if settings.gcp_location == "global":
        vertex_url = "https://aiplatform.googleapis.com/v1"

    if cred_type in {
        ProviderCredentialType.API_KEY.value,
        ProviderCredentialType.STATIC_BEARER.value,
    }:
        token = secret.payload.get("value") or secret.payload.get("bearer")
        if not token:
            raise ValueError("Secret payload missing token material")
        if provider == "openai":
            base_url = base_url or settings.llm_provider_url
            headers["Authorization"] = f"Bearer {token}"
        elif provider == "anthropic":
            base_url = base_url or "https://api.anthropic.com"
            headers["x-api-key"] = token
            headers.setdefault(
                "anthropic-version", transport.get("anthropic_version", "2023-06-01")
            )
        elif provider == "azure_openai":
            base_url = base_url or settings.azure_openai_endpoint or ""
            headers["api-key"] = token
            ver = transport.get("api_version") or settings.azure_openai_api_version
            if ver:
                query_params["api-version"] = ver
        elif provider == "google_ai":
            base_url = base_url or settings.google_ai_base_url
            headers["x-goog-api-key"] = token
        elif provider == "bedrock":  # Amazon Bedrock API key
            base_url = base_url or bedrock_url
            headers["Authorization"] = f"Bearer {token}"
        elif provider == "vertex":
            base_url = base_url or vertex_url
            headers["Authorization"] = f"Bearer {token}"
        else:
            # No default host: a key must never go to another provider.
            headers["Authorization"] = f"Bearer {token}"
    elif cred_type == ProviderCredentialType.GCP_SERVICE_ACCOUNT.value:
        try:
            token = gcp_token_provider.get_token_for_info(
                json.loads(secret.payload.get("value") or "")
            )
        except (ValueError, AttributeError, GcpTokenError) as exc:
            raise ValueError("Service account key is not usable") from exc
        headers["Authorization"] = f"Bearer {token}"
        base_url = base_url or (
            vertex_url if provider == "vertex" else settings.google_ai_base_url
        )
    elif cred_type == ProviderCredentialType.AWS_IAM_ROLE.value:
        base_url = base_url or bedrock_url
        try:
            signer = aws_credential_provider.signer(
                region, role_arn=str(secret.payload.get("value") or "").strip()
            )
        except AwsCredentialError as exc:
            raise ValueError("AWS role is not usable") from exc
    else:
        token = secret.payload.get("value")
        if token:
            headers["Authorization"] = f"Bearer {token}"

    if not base_url:
        raise ValueError(f"No base_url for provider credential {ref.credential_key}")

    return ProviderCredential(
        provider=provider,
        base_url=str(base_url).rstrip("/"),
        headers=headers,
        query_params=query_params,
        credential_ref_id=ref.id,
        signer=signer,
    )
