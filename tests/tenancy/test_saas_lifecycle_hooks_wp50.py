"""Core SaaS tenant lifecycle hooks for RAI-WP50 (companion to raicentral-cloud)."""

from __future__ import annotations

import uuid

import pytest

from rai_gateway.core.errors import ErrorCode, RaiException
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.models.tenancy import Tenant
from rai_gateway.tenancy.domain import TenantStatus
from rai_gateway.tenancy.service import (
    create_tenant,
    export_tenant_summary,
    get_tenant,
    purge_tenant_record,
    seed_tenant_owner,
    set_tenant_status,
)


def test_set_tenant_status_transitions(db_session) -> None:
    tenant = create_tenant(db_session, slug="saas-a", name="SaaS A")
    db_session.commit()

    suspended = set_tenant_status(
        db_session, tenant.id, TenantStatus.SUSPENDED.value
    )
    db_session.commit()
    assert suspended.status == TenantStatus.SUSPENDED.value

    with pytest.raises(RaiException) as exc:
        set_tenant_status(db_session, tenant.id, TenantStatus.SUSPENDED.value)
    assert exc.value.error_code == ErrorCode.INVALID_REQUEST

    active = set_tenant_status(db_session, tenant.id, TenantStatus.ACTIVE.value)
    db_session.commit()
    assert active.status == TenantStatus.ACTIVE.value

    offboarding = set_tenant_status(
        db_session, tenant.id, TenantStatus.OFFBOARDING.value
    )
    db_session.commit()
    assert offboarding.status == TenantStatus.OFFBOARDING.value

    with pytest.raises(RaiException) as denied:
        set_tenant_status(db_session, tenant.id, TenantStatus.ACTIVE.value)
    assert denied.value.error_code == ErrorCode.NOT_ALLOWED


def test_seed_owner_and_export_summary(db_session) -> None:
    tenant = create_tenant(db_session, slug="saas-b", name="SaaS B")
    db_session.commit()
    membership = seed_tenant_owner(
        db_session, tenant.id, user_id="owner-1", created_by="test"
    )
    db_session.commit()
    assert membership.role == GovernanceRole.ORGANIZATION_ADMIN.value
    assert membership.tenant_id == tenant.id

    summary = export_tenant_summary(db_session, tenant.id)
    assert summary["tenant"]["slug"] == "saas-b"
    assert summary["membership_count"] == 1
    assert "secret" not in str(summary).lower() or "secret" not in summary


def test_purge_requires_offboarding(db_session) -> None:
    tenant = create_tenant(db_session, slug="saas-c", name="SaaS C")
    db_session.commit()
    with pytest.raises(RaiException) as exc:
        purge_tenant_record(db_session, tenant.id)
    assert exc.value.error_code == ErrorCode.NOT_ALLOWED

    set_tenant_status(db_session, tenant.id, TenantStatus.OFFBOARDING.value)
    db_session.commit()
    tenant_id = tenant.id
    purge_tenant_record(db_session, tenant_id)
    db_session.commit()
    assert get_tenant(db_session, tenant_id) is None
    assert db_session.query(Tenant).filter(Tenant.id == tenant_id).first() is None


def test_purge_unknown_tenant(db_session) -> None:
    with pytest.raises(RaiException) as exc:
        purge_tenant_record(db_session, uuid.uuid4())
    assert exc.value.error_code == ErrorCode.INVALID_REQUEST
