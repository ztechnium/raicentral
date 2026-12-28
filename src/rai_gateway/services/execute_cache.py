"""Response cache for ``/v1/execute``.

Used only when the prompt version sets ``cache_policy.enabled``. A key covers everything
that shapes the answer, so an entry is never shared between systems, prompt versions,
templates, model policies or inputs. Redis problems count as a miss.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from rai_gateway.core.config import settings
from rai_gateway.core.observability import logger

DEFAULT_TTL_SECONDS = 300
MAX_TTL_SECONDS = 86_400
_PREFIX = "rai:execute"


def _client() -> Any:
    import redis

    return redis.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
        decode_responses=True,
    )


def cache_enabled(prompt_config: dict[str, Any]) -> bool:
    """Off for prompts with retrieval: their sources can change or be revoked."""
    return bool(
        settings.enable_cache
        and prompt_config.get("cache_policy", {}).get("enabled", False)
        and not prompt_config.get("rag_policy", {}).get("enabled", False)
    )


def cache_key(
    prompt_config: dict[str, Any],
    *,
    system_id: str,
    module: str,
    variables: dict[str, Any],
    candidates: list[dict[str, str]],
) -> str:
    material = json.dumps(
        [
            prompt_config["prompt_id"],
            prompt_config["version"],
            prompt_config["template"],
            prompt_config.get("policy_version"),
            prompt_config.get("judge_policy"),
            candidates,
            system_id,
            module,
            variables,
        ],
        sort_keys=True,
        default=str,
    )
    return f"{_PREFIX}:{hashlib.sha256(material.encode('utf-8')).hexdigest()}"


def lookup(key: str) -> dict[str, Any] | None:
    try:
        raw = _client().get(key)
        entry = json.loads(raw) if raw else None
    except Exception as exc:  # noqa: BLE001 — a miss is always safe
        logger.warning("execute_cache_unavailable", error=type(exc).__name__)
        return None
    if isinstance(entry, dict) and isinstance(entry.get("output"), str):
        return entry
    return None


def store(
    key: str, prompt_config: dict[str, Any], output: str, result: dict[str, Any]
) -> None:
    ttl = prompt_config.get("cache_policy", {}).get("ttl_seconds", DEFAULT_TTL_SECONDS)
    if not isinstance(ttl, int) or ttl <= 0:
        return
    entry = {
        "output": output,
        "model": result.get("model"),
        "provider": result.get("provider"),
    }
    try:
        _client().setex(key, min(ttl, MAX_TTL_SECONDS), json.dumps(entry))
    except Exception as exc:  # noqa: BLE001
        logger.warning("execute_cache_unavailable", error=type(exc).__name__)
