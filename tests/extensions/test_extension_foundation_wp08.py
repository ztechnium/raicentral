"""RAI-WP08 open-core extension foundation tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from rai_gateway.auth.passwords import hash_password
from rai_gateway.core.auth import create_admin_access_token
from rai_gateway.core.database import get_db
from rai_gateway.extensions.deps import require_extension
from rai_gateway.extensions.domain import ExtensionKind, ExtensionManifest
from rai_gateway.extensions.entitlements import EntitlementService
from rai_gateway.extensions.registry import ExtensionRegistry
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.main import app
from rai_gateway.models.database import AdminCredential, UserAccount, UserRole
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.policy.domain import PolicyEffect
from rai_gateway.policy.service import PolicyCollectionService
from rai_gateway.runtime_enforcement.adapters.base import RuntimeAdapterRegistry
from rai_gateway.runtime_enforcement.domain import (
    RuntimeActionRequest,
    RuntimeActionTarget,
    RuntimeEnforcementReasonCode,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService
from rai_gateway.services.admin_console import _ensure_default_rbac_seed


@pytest.fixture()
def extension_registry() -> ExtensionRegistry:
    reg = ExtensionRegistry()
    reg.register(
        ExtensionManifest(
            extension_id="demo.premium.pack",
            version="1.0.0",
            display_name="Demo Premium Pack",
            kind=ExtensionKind.PREMIUM,
            api_prefixes=("/v1/premium-demo",),
            ui_contributions=("nav.premium_demo",),
            event_types=("premium.demo.event",),
            job_handlers=("premium.demo.job",),
            permissions=("premium.demo:read",),
            migration_revisions=("demo_premium_001",),
        )
    )
    reg.register(
        ExtensionManifest(
            extension_id="core.sample",
            version="1.0.0",
            display_name="Core Sample",
            kind=ExtensionKind.CORE,
        )
    )
    return reg


def test_registry_rejects_unsupported_contract() -> None:
    reg = ExtensionRegistry()
    with pytest.raises(ValueError, match="Unsupported extension contract"):
        reg.register(
            ExtensionManifest(
                extension_id="x",
                version="1",
                display_name="X",
                contract_version="extensions.contract.v0",
            )
        )


def test_core_extension_active_without_entitlement(
    db_session, extension_registry
) -> None:
    svc = EntitlementService(db_session, registry=extension_registry)
    assert svc.is_extension_active("core.sample") is True
    assert svc.is_extension_active("demo.premium.pack") is False


def test_premium_active_only_with_valid_entitlement(
    db_session, extension_registry
) -> None:
    svc = EntitlementService(db_session, registry=extension_registry)
    now = datetime.now(timezone.utc)
    svc.upsert_entitlement(
        extension_id="demo.premium.pack",
        status="ACTIVE",
        valid_from=now - timedelta(hours=1),
        valid_to=now + timedelta(days=30),
        updated_by="tester",
    )
    assert svc.is_extension_active("demo.premium.pack") is True


def test_premium_expired_is_inactive(db_session, extension_registry) -> None:
    svc = EntitlementService(db_session, registry=extension_registry)
    now = datetime.now(timezone.utc)
    svc.upsert_entitlement(
        extension_id="demo.premium.pack",
        status="ACTIVE",
        valid_from=now - timedelta(days=10),
        valid_to=now - timedelta(seconds=1),
        updated_by="tester",
    )
    assert svc.is_extension_active("demo.premium.pack") is False


def test_require_extension_dependency_rejects_inactive(
    db_session, extension_registry
) -> None:
    from fastapi import Depends

    from rai_gateway.core.database import get_db
    from rai_gateway.extensions import registry as registry_module

    previous = registry_module._REGISTRY
    registry_module._REGISTRY = extension_registry  # noqa: SLF001 — test isolation
    app = FastAPI()

    @app.get("/premium")
    def premium(_ext: str = Depends(require_extension("demo.premium.pack"))):
        return {"ok": True}

    def _override():
        yield db_session

    app.dependency_overrides[get_db] = _override
    client = TestClient(app)
    try:
        response = client.get("/premium")
        assert response.status_code == 403
        assert response.json()["detail"]["error"] == "EXTENSION_INACTIVE"
    finally:
        registry_module._REGISTRY = previous  # noqa: SLF001


def test_core_policy_deny_unaffected_without_entitlements(
    db_session, runtime_stack, fake_adapter, extension_registry
) -> None:
    """Entitlement absence must not weaken core DENY (open-core safety)."""
    PolicyCollectionService(db_session).create_tool_rule(
        runtime_stack["system"].id,
        title="Deny delete",
        tool_id=runtime_stack["delete_tool"].id,
        mcp_server_id=runtime_stack["mcp"].id,
        effect=PolicyEffect.DENY.value,
        actor="tester",
    )
    # Premium inactive
    assert (
        EntitlementService(db_session, registry=extension_registry).is_extension_active(
            "demo.premium.pack"
        )
        is False
    )
    svc = RuntimeEnforcementService(
        db_session, adapter_registry=RuntimeAdapterRegistry([fake_adapter])
    )
    result = svc.enforce_and_execute(
        RuntimeActionRequest(
            integration_type="mcp",
            integration_id=runtime_stack["mcp"].id,
            tool_id=runtime_stack["delete_tool"].id,
            target=RuntimeActionTarget(type="PurchaseOrder"),
            parameters={"supplier": "SUP-104", "amount": 1, "currency": "EGP"},
            delegation_id=runtime_stack["delegation"].id,
        ),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert result.reason_code == RuntimeEnforcementReasonCode.POLICY_DENIED.value
    assert fake_adapter.invocation_count == 0


@pytest.fixture()
def extensions_api_client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_db, None)


def _seed_platform_admin(db_session, *, role_id: str = "platform_admin"):
    _ensure_default_rbac_seed(db_session)
    suffix = uuid.uuid4().hex[:8]
    email = f"platform-{suffix}@example.com"
    user_id = f"platform-{suffix}"
    db_session.add(
        UserAccount(
            user_id=user_id,
            email=email,
            name="Platform Admin",
            status="active",
        )
    )
    db_session.flush()
    db_session.add(
        AdminCredential(
            email=email,
            user_id=user_id,
            password_hash=hash_password("SecurePass123!"),
            is_active=True,
        )
    )
    db_session.add(UserRole(user_id=user_id, role_id=role_id))
    db_session.commit()
    token = create_admin_access_token(email=email, user_id=user_id, roles=[role_id])
    return {"headers": {"Authorization": f"Bearer {token}"}}


def _seed_tenant_user(db_session):
    _ensure_default_rbac_seed(db_session)
    suffix = uuid.uuid4().hex[:8]
    email = f"tenant-{suffix}@example.com"
    user_id = f"user-{suffix}"
    db_session.add(
        UserAccount(
            user_id=user_id,
            email=email,
            name="Tenant User",
            status="active",
        )
    )
    db_session.flush()
    db_session.add(
        AdminCredential(
            email=email,
            user_id=user_id,
            password_hash=hash_password("SecurePass123!"),
            is_active=True,
        )
    )
    db_session.add(
        OrganizationMembership(
            user_id=user_id,
            role=GovernanceRole.ORGANIZATION_ADMIN.value,
            status=MembershipStatus.ACTIVE.value,
            created_by=user_id,
        )
    )
    db_session.commit()
    return {"email": email, "password": "SecurePass123!"}


def test_extensions_api_requires_authentication(extensions_api_client) -> None:
    response = extensions_api_client.get("/admin/api/extensions")
    assert response.status_code in {401, 403}


def test_extensions_api_rejects_tenant_without_platform_permission(
    extensions_api_client, db_session
) -> None:
    tenant = _seed_tenant_user(db_session)
    login = extensions_api_client.post(
        "/v1/auth/login",
        json={"email": tenant["email"], "password": tenant["password"]},
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]

    listed = extensions_api_client.get(
        "/admin/api/extensions",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 403, listed.text

    detail = extensions_api_client.get(
        "/admin/api/extensions/demo.premium.pack",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert detail.status_code == 403, detail.text


def test_extensions_api_allows_platform_admin(
    extensions_api_client, db_session, extension_registry
) -> None:
    from rai_gateway.extensions import registry as registry_module

    previous = registry_module._REGISTRY
    registry_module._REGISTRY = extension_registry  # noqa: SLF001 — test isolation
    try:
        admin = _seed_platform_admin(db_session)
        listed = extensions_api_client.get(
            "/admin/api/extensions", headers=admin["headers"]
        )
        assert listed.status_code == 200, listed.text
        ids = {item["extension_id"] for item in listed.json()}
        assert "demo.premium.pack" in ids
        assert "core.sample" in ids

        detail = extensions_api_client.get(
            "/admin/api/extensions/core.sample", headers=admin["headers"]
        )
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["extension_id"] == "core.sample"
        assert body["active"] is True
    finally:
        registry_module._REGISTRY = previous  # noqa: SLF001
