"""FastAPI dependencies for premium extension activation."""

from __future__ import annotations

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from rai_gateway.core.database import get_db
from rai_gateway.extensions.entitlements import EntitlementService


def require_extension(extension_id: str):
    """Reject requests when a premium extension is inactive or expired."""

    def _dependency(db: Session = Depends(get_db)) -> str:
        if not EntitlementService(db).is_extension_active(extension_id):
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "EXTENSION_INACTIVE",
                    "extension_id": extension_id,
                    "message": (
                        "Extension is inactive, expired, or not entitled. "
                        "Core governance continues to enforce independently."
                    ),
                },
            )
        return extension_id

    return _dependency
