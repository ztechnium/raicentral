"""Read-only status of the tamper-evident audit trail."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from rai_gateway.audit_integrity.sealing import verify_recent
from rai_gateway.core.authorization import TenantContext, require_permission
from rai_gateway.core.database import get_db

router = APIRouter(prefix="/v1/audit-integrity", tags=["audit-integrity"])


@router.get("/verify")
def verify_audit_trail(
    limit: int = Query(default=5000, ge=1, le=50_000),
    _tenant: TenantContext = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Recompute the hash chain and check the signed checkpoints."""
    return verify_recent(db, limit=limit)
