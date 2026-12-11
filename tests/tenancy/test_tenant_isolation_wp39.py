"""RAI-WP39 SaaS tenant isolation architecture tests."""

from __future__ import annotations

import inspect
import uuid
from unittest.mock import patch

import pytest

from rai_gateway.core.authorization import resolve_tenant_context
from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.core.principal import Principal
from rai_gateway.events.outbox import enqueue_outbox_event
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.models.events import EventOutbox
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.models.tenancy import Tenant
from rai_gateway.services.admin_console import _ensure_default_rbac_seed
from rai_gateway.tenancy.domain import FORBIDDEN_TENANT_FIELDS, TenancyMode
from rai_gateway.tenancy.keys import (
    parse_job_envelope,
    tenant_cache_key,
    tenant_job_envelope,
    tenant_storage_key,
)
from rai_gateway.tenancy.scoping import assert_same_tenant
from rai_gateway.tenancy.service import (
    create_tenant,
    ensure_default_tenant,
    resolve_tenant_for_memberships,
)


def _principal(user_id: str) -> Principal:
    return Principal(
        user_id=user_id,
        email=f"{user_id}@example.com",
        session_id=None,
        platform_roles=(),
    )


def _membership(
    db_session, *, user_id: str, role: str, tenant_id: uuid.UUID | None = None
) -> OrganizationMembership:
    row = OrganizationMembership(
        user_id=user_id,
        tenant_id=tenant_id,
        role=role,
        status=MembershipStatus.ACTIVE.value,
        created_by=user_id,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_tenant_model_has_no_subsidiary_fields() -> None:
    source = inspect.getsource(Tenant)
    for field in FORBIDDEN_TENANT_FIELDS:
        assert field not in source
    column_names = {c.name for c in Tenant.__table__.columns}
    assert "parent_tenant_id" not in column_names
    assert "parent_id" not in column_names


def test_single_org_migrates_to_default_tenant(db_session) -> None:
    tenant = ensure_default_tenant(db_session)
    db_session.commit()
    assert tenant.slug == "default"
    assert tenant.status == "ACTIVE"
    again = ensure_default_tenant(db_session)
    assert again.id == tenant.id


def test_resolve_binds_tenant_id_in_single_mode(db_session) -> None:
    _ensure_default_rbac_seed(db_session)
    user_id = f"user-{uuid.uuid4().hex[:8]}"
    _membership(
        db_session,
        user_id=user_id,
        role=GovernanceRole.ORGANIZATION_ADMIN.value,
    )
    ctx = resolve_tenant_context(db_session, _principal(user_id))
    assert ctx.tenant_id is not None
    assert ctx.tenant_slug == "default"
    assert ctx.has_permission("registry:write")


def test_cache_and_storage_keys_isolate_tenants() -> None:
    a = uuid.uuid4()
    b = uuid.uuid4()
    assert tenant_cache_key(a, "policy", "x") != tenant_cache_key(b, "policy", "x")
    assert tenant_storage_key(a, "ab/cdef") != tenant_storage_key(b, "ab/cdef")
    assert tenant_storage_key(a, "ab/cdef").startswith(f"t/{a}/")


def test_job_envelope_requires_tenant_id() -> None:
    tid = uuid.uuid4()
    envelope = tenant_job_envelope(
        tenant_id=tid, job_type="onboarding.extract", payload={"session": "1"}
    )
    parsed_id, job_type, payload = parse_job_envelope(envelope)
    assert parsed_id == tid
    assert job_type == "onboarding.extract"
    assert payload["session"] == "1"

    with pytest.raises(ValueError, match="missing tenant_id"):
        parse_job_envelope({"job_type": "x", "payload": {}})


def test_outbox_event_carries_tenant_id(db_session) -> None:
    tenant = ensure_default_tenant(db_session)
    db_session.commit()
    from rai_gateway.tenancy.context import tenant_scope

    with tenant_scope(tenant_id=tenant.id, tenant_slug=tenant.slug):
        row = enqueue_outbox_event(
            db_session,
            event_type="test.tenant.event",
            aggregate_type="test",
            aggregate_id=uuid.uuid4(),
            payload={"ok": True},
        )
        db_session.commit()

    stored = db_session.query(EventOutbox).filter(EventOutbox.id == row.id).one()
    assert stored.tenant_id == tenant.id
    assert stored.payload.get("tenant_id") == str(tenant.id)


def test_assert_same_tenant_denies_cross_tenant() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    assert_same_tenant(a, a, resource_type="demo")
    with pytest.raises(RaiException) as exc:
        assert_same_tenant(a, b, resource_type="demo")
    assert exc.value.error_code == ErrorCode.NOT_ALLOWED


def test_multi_mode_rejects_spoofed_tenant_header(db_session) -> None:
    _ensure_default_rbac_seed(db_session)
    default = ensure_default_tenant(db_session)
    other = create_tenant(
        db_session, slug=f"other-{uuid.uuid4().hex[:6]}", name="Other"
    )
    db_session.commit()

    user_id = f"user-{uuid.uuid4().hex[:8]}"
    _membership(
        db_session,
        user_id=user_id,
        role=GovernanceRole.ORGANIZATION_ADMIN.value,
        tenant_id=default.id,
    )

    with patch(
        "rai_gateway.tenancy.service.tenancy_mode", return_value=TenancyMode.MULTI
    ):
        with pytest.raises(RaiException) as exc:
            resolve_tenant_context(
                db_session,
                _principal(user_id),
                requested_tenant_id=str(other.id),
            )
        assert exc.value.error_code == ErrorCode.NOT_ALLOWED
        assert "Cross-tenant" in exc.value.message


def test_multi_mode_allows_membership_tenant(db_session) -> None:
    _ensure_default_rbac_seed(db_session)
    default = ensure_default_tenant(db_session)
    other = create_tenant(db_session, slug=f"acme-{uuid.uuid4().hex[:6]}", name="Acme")
    db_session.commit()
    user_id = f"user-{uuid.uuid4().hex[:8]}"
    _membership(
        db_session,
        user_id=user_id,
        role=GovernanceRole.ORGANIZATION_ADMIN.value,
        tenant_id=default.id,
    )
    _membership(
        db_session,
        user_id=user_id,
        role=GovernanceRole.ORGANIZATION_ADMIN.value,
        tenant_id=other.id,
    )

    with patch(
        "rai_gateway.tenancy.service.tenancy_mode", return_value=TenancyMode.MULTI
    ):
        ctx = resolve_tenant_context(
            db_session,
            _principal(user_id),
            requested_tenant_id=str(other.id),
        )
        assert ctx.tenant_id == other.id
        assert ctx.tenant_slug == other.slug


def test_resolve_tenant_for_memberships_single_ignores_header(db_session) -> None:
    default = ensure_default_tenant(db_session)
    other = create_tenant(db_session, slug=f"x-{uuid.uuid4().hex[:6]}", name="X")
    db_session.commit()
    user_id = f"user-{uuid.uuid4().hex[:8]}"
    membership = _membership(
        db_session,
        user_id=user_id,
        role=GovernanceRole.RAI_OFFICER.value,
        tenant_id=default.id,
    )
    # Single mode always returns default even if a foreign id is requested.
    tenant = resolve_tenant_for_memberships(
        db_session, [membership], requested_tenant_id=str(other.id)
    )
    assert tenant.id == default.id
