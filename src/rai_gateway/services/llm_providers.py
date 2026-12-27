"""LLM provider abstraction for RAI Gateway.

Supports all major LLM providers:
- OpenAI (GPT-4, GPT-3.5)
- Azure OpenAI
- Anthropic (Claude)
- AWS Bedrock
- Google Vertex AI
- Ollama (local/on-prem)
"""

import json
import os
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from starlette.concurrency import run_in_threadpool

from rai_gateway.core import ai_provider
from rai_gateway.core.config import settings

DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


class LLMProviderBase(ABC):
    """Abstract base class for LLM providers."""

    @abstractmethod
    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        """Generate LLM response with provider-agnostic interface.

        Args:
            prompt: Template prompt string
            variables: Variables to fill in prompt
            model: Model identifier (provider-specific)
            **kwargs: Provider-specific generation params

        Returns:
            Dict with keys: output, model, usage, provider
        """
        pass

    async def list_models(self) -> Dict[str, Any]:
        """Return available models for provider.

        Returns a payload with:
        - provider: provider name
        - models: list[str]
        - source: live|fallback
        """
        return {
            "provider": "unknown",
            "models": [],
            "source": "fallback",
        }


class OpenAIProvider(LLMProviderBase):
    """OpenAI LLM provider implementation."""

    def __init__(self, api_key: Optional[str] = None, endpoint: Optional[str] = None):
        self.api_key = (
            api_key
            or settings.llm_provider_api_key
            or os.environ.get("LLM_PROVIDER_API_KEY")
        )
        self.endpoint = (
            endpoint
            or settings.llm_provider_url
            or os.environ.get("LLM_PROVIDER_URL", "https://api.openai.com/v1")
        )

    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        # Simple template fill
        prompt_filled = prompt.format(**variables)
        url = f"{self.endpoint}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt_filled}],
            "max_tokens": kwargs.get("max_tokens", 256),
            "temperature": kwargs.get("temperature", 0.7),
        }
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return {
            "output": data["choices"][0]["message"]["content"],
            "model": data.get("model", model),
            "usage": data.get("usage", {}),
            "provider": "openai",
        }

    async def list_models(self) -> Dict[str, Any]:
        fallback_models = [
            "gpt-4.1",
            "gpt-4o",
            "gpt-4o-mini",
            "o3-mini",
        ]
        if not self.api_key:
            return {
                "provider": "openai",
                "models": fallback_models,
                "source": "fallback",
            }

        url = f"{self.endpoint}/models"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            models = [
                item.get("id", "") for item in data.get("data", []) if item.get("id")
            ]
            # Keep chat-capable modern families only for admin UX clarity.
            filtered = sorted(
                [m for m in models if m.startswith("gpt-") or m.startswith("o")],
                reverse=True,
            )
            return {
                "provider": "openai",
                "models": filtered or fallback_models,
                "source": "live" if filtered else "fallback",
            }
        except Exception:
            return {
                "provider": "openai",
                "models": fallback_models,
                "source": "fallback",
            }


# Provider registry and selector
class SharedAIProvider(LLMProviderBase):
    """The RAI_AI_* connection, used for the provider it names."""

    def __init__(self, config: ai_provider.AIConfig):
        self.config = config

    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        result = await run_in_threadpool(
            ai_provider.generate_text,
            self.config,
            user=prompt.format(**variables),
            model=model,
            max_output_tokens=kwargs.get("max_tokens"),
            temperature=kwargs.get("temperature"),
        )
        return {
            "output": result.text,
            "model": model,
            "usage": result.usage or {},
            "provider": self.config.provider,
        }


def get_llm_provider(provider_name: str = "openai") -> LLMProviderBase:
    """The provider that answers ``/v1/execute``.

    RAI_AI_* serves the provider it names. Any other provider needs its own key.
    """
    shared, _problem = ai_provider.try_load_ai_config()
    if (
        shared is not None
        and ai_provider.normalize_provider(provider_name) == shared.provider
    ):
        return SharedAIProvider(shared)
    return _keyed_provider(provider_name)


def _keyed_provider(provider_name: str) -> LLMProviderBase:
    """A provider with its own key: the ones agents reach through the gateway."""
    providers = {
        "openai": OpenAIProvider,
        "azure_openai": AzureOpenAIProvider,
        "anthropic": AnthropicProvider,
        "bedrock": BedrockProvider,
        "vertex": VertexProvider,
        "ollama": OllamaProvider,
    }

    provider_class = providers.get(provider_name.lower())
    if not provider_class:
        raise NotImplementedError(
            f"Provider '{provider_name}' not supported. "
            f"Available: {', '.join(providers.keys())}, or the one set by RAI_AI_*"
        )

    return provider_class()


class AzureOpenAIProvider(LLMProviderBase):
    """Azure OpenAI provider (enterprise deployments)."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        endpoint: Optional[str] = None,
        deployment: Optional[str] = None,
    ):
        self.api_key = (
            api_key
            or settings.azure_openai_api_key
            or os.environ.get("AZURE_OPENAI_API_KEY")
        )
        self.endpoint = (
            endpoint
            or settings.azure_openai_endpoint
            or os.environ.get("AZURE_OPENAI_ENDPOINT")
        )
        self.deployment = (
            deployment
            or settings.azure_openai_deployment
            or os.environ.get("AZURE_OPENAI_DEPLOYMENT")
        )
        self.api_version = settings.azure_openai_api_version or os.environ.get(
            "AZURE_OPENAI_API_VERSION", "2024-02-15-preview"
        )

    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        prompt_filled = prompt.format(**variables)
        url = f"{self.endpoint}/openai/deployments/{self.deployment or model}/chat/completions?api-version={self.api_version}"
        headers = {"api-key": self.api_key, "Content-Type": "application/json"}
        payload = {
            "messages": [{"role": "user", "content": prompt_filled}],
            "max_tokens": kwargs.get("max_tokens", 256),
            "temperature": kwargs.get("temperature", 0.7),
        }
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return {
            "output": data["choices"][0]["message"]["content"],
            "model": data.get("model", self.deployment or model),
            "usage": data.get("usage", {}),
            "provider": "azure_openai",
        }

    async def list_models(self) -> Dict[str, Any]:
        models: List[str] = []
        if self.deployment:
            models.append(self.deployment)
        models.extend(
            [
                "gpt-4o",
                "gpt-4o-mini",
                "gpt-4.1",
            ]
        )
        deduped = list(dict.fromkeys(models))
        return {
            "provider": "azure_openai",
            "models": deduped,
            "source": "fallback",
        }


class AnthropicProvider(LLMProviderBase):
    """Anthropic Claude provider."""

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = (
            api_key or settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY")
        )
        self.endpoint = "https://api.anthropic.com/v1"

    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        prompt_filled = prompt.format(**variables)
        url = f"{self.endpoint}/messages"
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model or "claude-3-5-sonnet-20241022",
            "messages": [{"role": "user", "content": prompt_filled}],
            "max_tokens": kwargs.get("max_tokens", 1024),
            "temperature": kwargs.get("temperature", 0.7),
        }
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return {
            "output": data["content"][0]["text"],
            "model": data.get("model", model),
            "usage": data.get("usage", {}),
            "provider": "anthropic",
        }

    async def list_models(self) -> Dict[str, Any]:
        # Anthropic model listing APIs vary by account/features; keep curated defaults.
        return {
            "provider": "anthropic",
            "models": [
                "claude-3-5-sonnet-20241022",
                "claude-3-5-haiku-20241022",
                "claude-3-opus-20240229",
            ],
            "source": "fallback",
        }


class BedrockProvider(LLMProviderBase):
    """AWS Bedrock provider (Converse API, any chat model)."""

    def __init__(self, region: Optional[str] = None):
        self.region = region or settings.aws_region

    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        from rai_gateway.provider_gateway.credentials.aws import (
            aws_credential_provider,
        )

        prompt_filled = prompt.format(**variables)
        signer = await run_in_threadpool(aws_credential_provider.signer, self.region)
        base = (
            settings.bedrock_runtime_url
            or f"https://bedrock-runtime.{self.region}.amazonaws.com"
        )
        url = f"{base.rstrip('/')}/model/{quote(model, safe='')}/converse"
        body = json.dumps(
            {
                "messages": [{"role": "user", "content": [{"text": prompt_filled}]}],
                "inferenceConfig": {
                    "maxTokens": kwargs.get("max_tokens", 1024),
                    "temperature": kwargs.get("temperature", 0.7),
                },
            }
        ).encode("utf-8")
        headers = signer.sign("POST", url, {"content-type": "application/json"}, body)
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(url, headers=headers, content=body)
            resp.raise_for_status()
            data = resp.json()
        usage = data.get("usage") or {}
        return {
            "output": "".join(
                block.get("text", "")
                for block in data["output"]["message"].get("content", [])
            ),
            "model": model,
            "usage": {
                "prompt_tokens": usage.get("inputTokens", 0),
                "completion_tokens": usage.get("outputTokens", 0),
            },
            "provider": "bedrock",
        }

    async def list_models(self) -> Dict[str, Any]:
        from rai_gateway.provider_gateway.credentials.aws import (
            aws_credential_provider,
        )

        fallback = [
            "anthropic.claude-3-sonnet-20240229-v1:0",
            "anthropic.claude-3-haiku-20240307-v1:0",
            "amazon.titan-text-express-v1",
        ]
        try:
            signer = await run_in_threadpool(
                aws_credential_provider.signer, self.region
            )
            url = f"https://bedrock.{self.region}.amazonaws.com/foundation-models"
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(url, headers=signer.sign("GET", url, {}, b""))
                resp.raise_for_status()
            models = [
                item["modelId"]
                for item in resp.json().get("modelSummaries", [])
                if item.get("modelId")
            ]
            return {
                "provider": "bedrock",
                "models": sorted(models) or fallback,
                "source": "live" if models else "fallback",
            }
        except Exception:
            return {"provider": "bedrock", "models": fallback, "source": "fallback"}


class VertexProvider(LLMProviderBase):
    """Google Vertex AI provider (Gemini ``generateContent``)."""

    def __init__(
        self, project_id: Optional[str] = None, location: Optional[str] = None
    ):
        self.project_id = project_id or settings.gcp_project_id
        self.location = location or settings.gcp_location

    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        from rai_gateway.provider_gateway.credentials.gcp_token import (
            gcp_token_provider,
        )

        if not self.project_id:
            raise RuntimeError("GCP_PROJECT_ID is required for Vertex AI")
        prompt_filled = prompt.format(**variables)
        token = await run_in_threadpool(gcp_token_provider.get_token)
        host = (
            "aiplatform.googleapis.com"
            if self.location == "global"
            else f"{self.location}-aiplatform.googleapis.com"
        )
        url = (
            f"https://{host}/v1/projects/{self.project_id}/locations/{self.location}"
            f"/publishers/google/models/{quote(model, safe='')}:generateContent"
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt_filled}]}],
            "generationConfig": {
                "maxOutputTokens": kwargs.get("max_tokens", 1024),
                "temperature": kwargs.get("temperature", 0.7),
            },
        }
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                url, headers={"Authorization": f"Bearer {token}"}, json=payload
            )
            resp.raise_for_status()
            data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Vertex AI returned no answer")
        usage = data.get("usageMetadata") or {}
        return {
            "output": "".join(
                part.get("text", "")
                for part in candidates[0].get("content", {}).get("parts", [])
            ),
            "model": data.get("modelVersion", model),
            "usage": {
                "prompt_tokens": usage.get("promptTokenCount", 0),
                "completion_tokens": usage.get("candidatesTokenCount", 0),
            },
            "provider": "vertex",
        }

    async def list_models(self) -> Dict[str, Any]:
        return {
            "provider": "vertex",
            "models": [
                "gemini-1.5-pro-001",
                "gemini-1.5-flash-001",
                "gemini-2.0-flash-001",
            ],
            "source": "fallback",
        }


class OllamaProvider(LLMProviderBase):
    """Ollama provider for local/on-prem LLMs."""

    def __init__(self, endpoint: Optional[str] = None):
        self.endpoint = (
            endpoint
            or settings.ollama_endpoint
            or os.environ.get("OLLAMA_ENDPOINT", "http://localhost:11434")
        )

    async def generate(
        self, prompt: str, variables: Dict[str, Any], model: str, **kwargs
    ) -> Dict[str, Any]:
        prompt_filled = prompt.format(**variables)
        url = f"{self.endpoint}/api/generate"
        payload = {
            "model": model or "llama2",
            "prompt": prompt_filled,
            "stream": False,
            "options": {
                "temperature": kwargs.get("temperature", 0.7),
                "num_predict": kwargs.get("max_tokens", 256),
            },
        }

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        return {
            "output": data.get("response", ""),
            "model": data.get("model", model),
            "usage": {
                "prompt_tokens": data.get("prompt_eval_count", 0),
                "completion_tokens": data.get("eval_count", 0),
            },
            "provider": "ollama",
        }

    async def list_models(self) -> Dict[str, Any]:
        fallback = ["llama3", "mistral", "qwen2.5"]
        try:
            url = f"{self.endpoint}/api/tags"
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
            models = [
                item.get("name", "")
                for item in data.get("models", [])
                if item.get("name")
            ]
            return {
                "provider": "ollama",
                "models": models or fallback,
                "source": "live" if models else "fallback",
            }
        except Exception:
            return {"provider": "ollama", "models": fallback, "source": "fallback"}


async def list_provider_models(provider_name: str) -> Dict[str, Any]:
    """List models for provider; use live fetch when supported."""
    if provider_name == "auto":
        models: List[str] = []
        if settings.llm_provider_api_key:
            models.append(DEFAULT_OPENAI_MODEL)
        if settings.anthropic_api_key:
            models.append("claude-3-5-sonnet-20241022")
        if settings.azure_openai_deployment:
            models.append(settings.azure_openai_deployment)
        if settings.gcp_project_id:
            models.append("gemini-1.5-pro-001")
        if settings.aws_region:
            models.append("anthropic.claude-3-sonnet-20240229-v1:0")
        if settings.ollama_endpoint:
            models.append("llama3")
        deduped = list(dict.fromkeys([m for m in models if m]))
        return {
            "provider": "auto",
            "models": deduped,
            "source": "fallback",
        }

    shared, _problem = ai_provider.try_load_ai_config()
    if shared and shared.provider in ("gemini", "openai_compatible"):
        if ai_provider.normalize_provider(provider_name) == shared.provider:
            return {
                "provider": shared.provider,
                "models": [shared.model],
                "source": "fallback",
            }
    return await _keyed_provider(provider_name).list_models()
