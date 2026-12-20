"""Typed widget results: ready / no_data / unavailable / partial.

Failed or unsupported sources are never reported as numeric zero.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from rai_gateway.core.config import settings


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ready(data: Any, *, source: str) -> dict[str, Any]:
    return {"state": "ready", "data": data, "asOf": _now(), "source": source}


def partial(data: Any, *, reason: str, source: str) -> dict[str, Any]:
    return {
        "state": "partial",
        "data": data,
        "reason": reason,
        "asOf": _now(),
        "source": source,
    }


def no_data(reason: str) -> dict[str, Any]:
    return {"state": "no_data", "reason": reason}


def unavailable(reason: str) -> dict[str, Any]:
    return {"state": "unavailable", "reason": reason}


def require_role_dashboards_enabled() -> None:
    """Router dependency: the dashboard projections are a switchable feature."""
    if not settings.role_dashboards_enabled:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "FEATURE_DISABLED",
                "message": "Role dashboards are disabled",
            },
        )
