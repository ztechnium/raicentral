"""Agent control API: message, handoff and framework-event decisions."""

from __future__ import annotations

import uuid
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rai_gateway.agent_control.runtime import AgentControlRuntime
from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.framework_integrations.domain import NativeFrameworkEvent
from rai_gateway.framework_integrations.registry import (
    list_framework_capabilities,
    supported_framework_ids,
)
from rai_gateway.identity.errors import AuthorityDeniedError
from rai_gateway.identity.resolver import RuntimeAuthorityResolver
from rai_gateway.message_interception.domain import DestinationBinding, DestinationKind
from rai_gateway.message_interception.service import MessageInterceptionService
from rai_gateway.models.database import AdminAudit
from rai_gateway.models.delegation_interception import DelegationHandoffReceipt
from rai_gateway.models.message_interception import (
    MessageInterceptionApproval,
    MessageInterceptionReceipt,
)

router = APIRouter(prefix="/v1/agent-control", tags=["agent-control"])


class MessageBody(BaseModel):
    direction: Literal["INPUT", "OUTPUT"] = "INPUT"
    destination_kind: DestinationKind
    destination_id: str = Field(min_length=1, max_length=512)
    content: str | dict[str, Any]
    approval_id: UUID | None = None
    correlation_id: str | None = Field(default=None, max_length=128)


class HandoffBody(BaseModel):
    receiver_identity_id: UUID
    requested_scope: dict[str, Any] = Field(default_factory=dict)
    parent_delegation_id: UUID | None = None
    payload: str | dict[str, Any] | None = None
    expires_in_seconds: int = Field(default=3600, ge=60, le=86400)
    correlation_id: str | None = Field(default=None, max_length=128)


class FrameworkEventBody(BaseModel):
    kind: Literal["MESSAGE", "TOOL", "HANDOFF"]
    event_name: str
    correlation_id: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    client_preferred_effect: str | None = None


def _runtime(
    db: Session = Depends(get_db),
    x_rai_agent_key: str | None = Header(default=None, alias="X-RAI-Agent-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> AgentControlRuntime:
    """The calling agent. A user session does not identify one."""
    secret = x_rai_agent_key
    if not secret and authorization and authorization.lower().startswith("bearer "):
        secret = authorization[7:].strip()
    try:
        if not secret:
            raise AuthorityDeniedError("UNKNOWN_CREDENTIAL", "Missing agent credential")
        authority = RuntimeAuthorityResolver(db).resolve_from_credential(secret)
    except AuthorityDeniedError as exc:
        raise HTTPException(
            status_code=401, detail={"error": "UNAUTHENTICATED", "message": str(exc)}
        ) from exc
    return AgentControlRuntime(db, authority=authority, credential_secret=secret)


def _decision(allowed: bool, body: dict[str, Any]) -> JSONResponse:
    return JSONResponse(status_code=200 if allowed else 403, content=body)


@router.post("/messages")
def authorize_message(
    body: MessageBody, runtime: AgentControlRuntime = Depends(_runtime)
) -> JSONResponse:
    """Decide a message before it is sent (INPUT) or released (OUTPUT)."""
    result = runtime.authorize_message(
        direction=body.direction,
        destination=DestinationBinding(
            kind=body.destination_kind.value, identifier=body.destination_id
        ),
        content=body.content,
        approval_id=body.approval_id,
        correlation_id=body.correlation_id,
    )
    return _decision(result.allowed, result.to_dict())


@router.post("/handoffs")
def authorize_handoff(
    body: HandoffBody, runtime: AgentControlRuntime = Depends(_runtime)
) -> JSONResponse:
    """Decide a handoff from the calling agent; creates the delegation if allowed."""
    result = runtime.authorize_handoff(**body.model_dump())
    return _decision(result.allowed, result.to_dict())


@router.get("/frameworks")
def list_frameworks(
    _tenant: TenantContext = Depends(require_permission("registry:read")),
) -> dict[str, Any]:
    return {
        "items": [
            {
                "framework": item.framework,
                "display_name": item.display_name,
                "supported_events": sorted(item.supported_events),
                "acs_operations": sorted(item.acs_operations),
            }
            for item in list_framework_capabilities()
        ]
    }


@router.post("/frameworks/{framework}/events")
def authorize_framework_event(
    framework: str,
    body: FrameworkEventBody,
    runtime: AgentControlRuntime = Depends(_runtime),
) -> JSONResponse:
    """Decide a framework-native event and answer in the framework's own shape."""
    if framework not in supported_framework_ids():
        raise HTTPException(
            status_code=404,
            detail={"error": "NOT_FOUND", "message": "Unknown framework"},
        )
    decision = runtime.authorize_framework_event(
        NativeFrameworkEvent(framework=framework, **body.model_dump())
    )
    return _decision(decision.allowed, decision.to_dict())


@router.get("/message-receipts")
def list_message_receipts(
    db: Session = Depends(get_db),
    _tenant: TenantContext = Depends(require_permission("registry:read")),
    decision: str | None = None,
    correlation_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    query = db.query(MessageInterceptionReceipt)
    if decision:
        query = query.filter(MessageInterceptionReceipt.decision == decision)
    if correlation_id:
        query = query.filter(
            MessageInterceptionReceipt.correlation_id == correlation_id
        )
    rows = (
        query.order_by(MessageInterceptionReceipt.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {"items": [_message_receipt(row) for row in rows]}


@router.get("/handoff-receipts")
def list_handoff_receipts(
    db: Session = Depends(get_db),
    _tenant: TenantContext = Depends(require_permission("registry:read")),
    decision: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    query = db.query(DelegationHandoffReceipt)
    if decision:
        query = query.filter(DelegationHandoffReceipt.decision == decision)
    rows = (
        query.order_by(DelegationHandoffReceipt.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {
        "items": [
            {
                "id": str(row.id),
                "sender_identity_id": str(row.sender_identity_id),
                "receiver_identity_id": str(row.receiver_identity_id),
                "parent_delegation_id": str(row.parent_delegation_id)
                if row.parent_delegation_id
                else None,
                "decision": row.decision,
                "reason_code": row.reason_code,
                "human_explanation": row.human_explanation,
                "effective_scope": row.effective_scope,
                "chain_depth": row.chain_depth,
                "correlation_id": row.correlation_id,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/message-approvals")
def list_message_approvals(
    db: Session = Depends(get_db),
    _tenant: TenantContext = Depends(require_permission("approvals:read")),
    status: Literal["PENDING", "GRANTED", "REJECTED"] = "PENDING",
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    rows = (
        db.query(MessageInterceptionApproval, MessageInterceptionReceipt)
        .outerjoin(
            MessageInterceptionReceipt,
            MessageInterceptionReceipt.id
            == MessageInterceptionApproval.request_receipt_id,
        )
        .filter(MessageInterceptionApproval.status == status)
        .order_by(MessageInterceptionApproval.created_at.desc())
        .limit(limit)
        .all()
    )
    return {"items": [_approval(row, receipt) for row, receipt in rows]}


@router.post("/message-approvals/{approval_id}/{decision}")
def decide_message_approval(
    approval_id: UUID,
    decision: Literal["grant", "reject"],
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("approvals:approve")),
) -> dict[str, Any]:
    row = (
        db.query(MessageInterceptionApproval)
        .filter(MessageInterceptionApproval.id == approval_id)
        .with_for_update()
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "NOT_FOUND"})
    if row.status != "PENDING":
        raise HTTPException(
            status_code=409,
            detail={"error": "ALREADY_DECIDED", "message": f"Approval is {row.status}"},
        )
    service = MessageInterceptionService(db)
    if decision == "grant":
        row = service.grant_approval(approval_id)
    else:
        row = service.reject_approval(approval_id)
    db.add(
        AdminAudit(
            trace_id=uuid.uuid4().hex,
            actor_user_id=tenant.user_id,
            actor_role=", ".join(sorted(str(r) for r in tenant.roles)) or "user",
            action=f"message_approval.{row.status.lower()}",
            target={"approval_id": str(row.id), "binding_digest": row.binding_digest},
        )
    )
    db.commit()
    return _approval(row, service.get_receipt(row.request_receipt_id))


def _message_receipt(row: MessageInterceptionReceipt) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "direction": row.direction,
        "destination_kind": row.destination_kind,
        "destination_id": row.destination_id,
        "content_digest": row.content_digest,
        "content_byte_length": row.content_byte_length,
        "decision": row.decision,
        "reason_code": row.reason_code,
        "human_explanation": row.human_explanation,
        "matched_rule_ids": row.matched_rule_ids or [],
        "approval_id": str(row.approval_id) if row.approval_id else None,
        "correlation_id": row.correlation_id,
        "actor_ref": row.actor_ref,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _approval(
    row: MessageInterceptionApproval, receipt: MessageInterceptionReceipt | None
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "request": _message_receipt(receipt) if receipt else None,
    }
