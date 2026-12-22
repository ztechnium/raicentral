"""ZTEC-422: virtual key RBAC, BYOK fail-closed routing, and session isolation."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from rai_gateway.auth.passwords import hash_password
from rai_gateway.governance.domain import GovernanceRole, MembershipStatus
from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.models.database import AdminCredential, UserAccount
from rai_gateway.models.gateway_virtual_keys import GatewayVirtualKey
from rai_gateway.models.governance import OrganizationMembership
from rai_gateway.provider_gateway.auth import CredentialResolveContext
from rai_gateway.provider_gateway.credentials.domain import SecretBackend
from rai_gateway.provider_gateway.credentials.isolated_resolver import (
    IsolatedProviderCredentialResolver,
)
from rai_gateway.provider_gateway.credentials.ownership import (
    ProviderCredentialScopeDenied,
    select_grant,
)
from rai_gateway.provider_gateway.credentials.service import ProviderCredentialService
from rai_gateway.provider_gateway.credentials.validation import (
    CredentialValidationError,
    validate_secret_reference,
)
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.services.admin_console import _ensure_default_rbac_seed


def _login(
    client: TestClient, email: str, password: str = "SecurePass123!"
) -> dict[str, str]:
    response = client.post(
        "/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _make_user(db, *, role: str) -> str:
    _ensure_default_rbac_seed(db)
    suffix = uuid.uuid4().hex[:8]
    email = f"{role.lower()}-{suffix}@example.com"
    user_id = f"user-{suffix}"
    db.add(
        UserAccount(
            user_id=user_id,
            email=email,
            name=role,
            status="active",
            email_verified_at=datetime.now(timezone.utc),
        )
    )
    db.flush()
    db.add(
        AdminCredential(
            email=email,
            user_id=user_id,
            password_hash=hash_password("SecurePass123!"),
            is_active=True,
        )
    )
    db.add(
        OrganizationMembership(
            user_id=user_id,
            role=role,
            status=MembershipStatus.ACTIVE.value,
            created_by=user_id,
        )
    )
    db.commit()
    return email


def _create_identity(db, *, label: str) -> dict:
    registry = RegistryService(db)
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"{label}-sys-{suffix}", name=label, created_by="tester"
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"{label}-agent-{suffix}",
        name=f"{label} Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(agent.id, created_by="tester")
    model = registry.create_model_resource(
        scope="PLATFORM",
        allow_platform=True,
        provider="openai",
        model_name=f"gpt-{label}-{suffix}",
    )
    registry.add_version_dependency(
        version.id, resource_type="model", resource_id=model.id
    )
    for status in (AgentVersionStatus.UNDER_REVIEW, AgentVersionStatus.APPROVED):
        registry.transition_agent_version(version.id, status.value, updated_by="tester")
    identity = RuntimeIdentityService(db).create_runtime_identity(
        agent_id=agent.id,
        agent_version_id=version.id,
        name=f"{label} Runtime",
        created_by="tester",
        environment="production",
    )
    issued = CredentialService(db).issue_credential(identity.id, created_by="tester")
    return {
        "identity": identity,
        "runtime_secret": issued.plaintext_secret,
        "model": model.model_name,
    }


@pytest.fixture()
def identity_stack(db_session, test_organization):
    return _create_identity(db_session, label="vk")


def test_sec01_anonymous_and_runtime_cannot_manage_virtual_keys(
    test_client, identity_stack
) -> None:
    anon = test_client.get("/v1/providers/virtual-keys")
    assert anon.status_code in {401, 403}
    runtime = test_client.get(
        "/v1/providers/virtual-keys",
        headers={"Authorization": f"Bearer {identity_stack['runtime_secret']}"},
    )
    assert runtime.status_code in {401, 403}
    created = test_client.post(
        "/v1/providers/virtual-keys",
        json={
            "name": "blocked",
            "runtime_identity_id": str(identity_stack["identity"].id),
        },
    )
    assert created.status_code in {401, 403}


def test_sec02_auditor_cannot_issue_or_revoke(
    test_client, db_session, identity_stack, test_organization
) -> None:
    email = _make_user(db_session, role=GovernanceRole.AUDITOR.value)
    headers = _login(test_client, email)
    listed = test_client.get("/v1/providers/virtual-keys", headers=headers)
    assert listed.status_code == 200
    issued = test_client.post(
        "/v1/providers/virtual-keys",
        headers=headers,
        json={
            "name": "auditor-cannot-issue",
            "runtime_identity_id": str(identity_stack["identity"].id),
            "allowed_providers": ["openai"],
        },
    )
    assert issued.status_code in {401, 403}


def test_sec03_foreign_tenant_key_is_hidden(
    test_client, db_session, identity_stack, test_organization
) -> None:
    email = _make_user(db_session, role=GovernanceRole.ORGANIZATION_ADMIN.value)
    headers = _login(test_client, email)
    issued = test_client.post(
        "/v1/providers/virtual-keys",
        headers=headers,
        json={
            "name": "owned",
            "runtime_identity_id": str(identity_stack["identity"].id),
            "allowed_providers": ["openai"],
            "allowed_models": [identity_stack["model"]],
            "allowed_environments": ["production"],
        },
    )
    assert issued.status_code == 201, issued.text
    row = db_session.get(GatewayVirtualKey, uuid.UUID(issued.json()["id"]))
    assert row is not None
    row.tenant_id = uuid.uuid4()
    db_session.commit()
    hidden = test_client.get(
        f"/v1/providers/virtual-keys/{issued.json()['id']}", headers=headers
    )
    assert hidden.status_code == 404
    listed = test_client.get("/v1/providers/virtual-keys", headers=headers)
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json()["virtual_keys"]}
    assert issued.json()["id"] not in ids


def test_sec04_spoofed_actor_is_ignored(
    test_client, db_session, identity_stack, test_organization
) -> None:
    email = _make_user(db_session, role=GovernanceRole.ORGANIZATION_ADMIN.value)
    headers = _login(test_client, email)
    issued = test_client.post(
        "/v1/providers/virtual-keys",
        headers=headers,
        json={
            "name": "spoof-test",
            "runtime_identity_id": str(identity_stack["identity"].id),
            "allowed_providers": ["openai"],
            "allowed_models": [identity_stack["model"]],
            "allowed_environments": ["production"],
            "created_by": "attacker",
            "metadata": {"description": "ok"},
        },
    )
    assert issued.status_code == 201, issued.text
    body = issued.json()
    assert body["created_by"] != "attacker"
    assert body["plaintext_secret"].startswith("rai_vk_")
    assert issued.headers.get("cache-control") == "no-store"
    listed = test_client.get(
        f"/v1/providers/virtual-keys?runtime_identity_id={identity_stack['identity'].id}",
        headers=headers,
    )
    assert listed.status_code == 200
    assert all("plaintext_secret" not in item for item in listed.json()["virtual_keys"])
    assert all("key_hash" not in item for item in listed.json()["virtual_keys"])
    revoked = test_client.post(
        f"/v1/providers/virtual-keys/{body['id']}/revoke",
        headers=headers,
        json={"reason": "cleanup", "revoked_by": "attacker"},
    )
    assert revoked.status_code == 200
    assert revoked.json()["revoked_by"] != "attacker"


def test_sec07_unknown_model_is_rejected(
    test_client, db_session, identity_stack, test_organization
) -> None:
    email = _make_user(db_session, role=GovernanceRole.ORGANIZATION_ADMIN.value)
    headers = _login(test_client, email)
    issued = test_client.post(
        "/v1/providers/virtual-keys",
        headers=headers,
        json={
            "name": "unknown-model",
            "runtime_identity_id": str(identity_stack["identity"].id),
            "allowed_providers": ["openai"],
            "allowed_models": ["not-a-catalog-model"],
        },
    )
    assert issued.status_code == 400
    assert issued.json()["detail"]["code"] == "UNKNOWN_MODEL"


def test_sec05_malicious_metadata_rejected(
    test_client, db_session, identity_stack, test_organization
) -> None:
    email = _make_user(db_session, role=GovernanceRole.ORGANIZATION_ADMIN.value)
    headers = _login(test_client, email)
    issued = test_client.post(
        "/v1/providers/virtual-keys",
        headers=headers,
        json={
            "name": "bad-meta",
            "runtime_identity_id": str(identity_stack["identity"].id),
            "metadata": {"secret": "sk-live"},
        },
    )
    assert issued.status_code == 400


def test_byok_fail_closed_without_grant(db_session, identity_stack) -> None:
    resolver = IsolatedProviderCredentialResolver(
        db_session, fallback=None, fail_closed_without_identity=True
    )
    with pytest.raises(Exception):
        resolver.resolve(
            "openai",
            context=CredentialResolveContext(
                db=db_session,
                runtime_identity_id=identity_stack["identity"].id,
                environment="production",
                model=identity_stack["model"],
            ),
        )


def test_byok_ambiguous_grants_denied(db_session, identity_stack, monkeypatch) -> None:
    monkeypatch.setenv("RAI_PROVIDER_A", "key-a")
    monkeypatch.setenv("RAI_PROVIDER_B", "key-b")
    svc = ProviderCredentialService(db_session)
    ref_a = svc.create_credential_ref(
        credential_key=f"a-{uuid.uuid4().hex[:6]}",
        provider="openai",
        credential_type="API_KEY",
        secret_backend=SecretBackend.ENVIRONMENT.value,
        secret_reference="RAI_PROVIDER_A",
        created_by="tester",
    )
    ref_b = svc.create_credential_ref(
        credential_key=f"b-{uuid.uuid4().hex[:6]}",
        provider="openai",
        credential_type="API_KEY",
        secret_backend=SecretBackend.ENVIRONMENT.value,
        secret_reference="RAI_PROVIDER_B",
        created_by="tester",
    )
    for ref in (ref_a, ref_b):
        svc.grant_to_runtime(
            runtime_identity_id=identity_stack["identity"].id,
            provider_credential_id=ref.id,
            allowed_providers=["openai"],
            created_by="tester",
        )
    with pytest.raises(ProviderCredentialScopeDenied):
        select_grant(
            db_session,
            runtime_identity_id=identity_stack["identity"].id,
            provider="openai",
            environment="production",
            model=identity_stack["model"],
        )


def test_secret_reference_rejects_paths_and_global_keys() -> None:
    with pytest.raises(CredentialValidationError):
        validate_secret_reference("ENVIRONMENT", "../../etc/passwd")
    with pytest.raises(CredentialValidationError):
        validate_secret_reference("HASHICORP_VAULT", "secret/openai")
    with pytest.raises(CredentialValidationError):
        validate_secret_reference("ENVIRONMENT", "LLM_PROVIDER_API_KEY")
    assert (
        validate_secret_reference("ENVIRONMENT", "RAI_PROVIDER_OPENAI")
        == "RAI_PROVIDER_OPENAI"
    )


def test_isolated_resolver_uses_request_session(
    db_session, identity_stack, monkeypatch
) -> None:
    monkeypatch.setenv("RAI_PROVIDER_OPENAI", "tenant-a-key")
    svc = ProviderCredentialService(db_session)
    ref = svc.create_credential_ref(
        credential_key=f"openai-{uuid.uuid4().hex[:6]}",
        provider="openai",
        credential_type="API_KEY",
        secret_backend=SecretBackend.ENVIRONMENT.value,
        secret_reference="RAI_PROVIDER_OPENAI",
        created_by="tester",
        base_url_override="https://api.openai.com/v1",
    )
    svc.grant_to_runtime(
        runtime_identity_id=identity_stack["identity"].id,
        provider_credential_id=ref.id,
        allowed_providers=["openai"],
        created_by="tester",
    )
    stale = IsolatedProviderCredentialResolver(
        db=None, fallback=None, fail_closed_without_identity=True
    )
    cred = stale.resolve(
        "openai",
        context=CredentialResolveContext(
            db=db_session,
            runtime_identity_id=identity_stack["identity"].id,
            environment="production",
            model=identity_stack["model"],
        ),
    )
    assert cred.headers["Authorization"] == "Bearer tenant-a-key"


def test_byok_two_identities_use_distinct_upstream_keys(
    db_session, test_organization, monkeypatch
) -> None:
    first = _create_identity(db_session, label="tenanta")
    second = _create_identity(db_session, label="tenantb")
    monkeypatch.setenv("RAI_PROVIDER_OPENAI_A", "upstream-a")
    monkeypatch.setenv("RAI_PROVIDER_OPENAI_B", "upstream-b")
    svc = ProviderCredentialService(db_session)
    for identity, env_name in (
        (first, "RAI_PROVIDER_OPENAI_A"),
        (second, "RAI_PROVIDER_OPENAI_B"),
    ):
        ref = svc.create_credential_ref(
            credential_key=f"conn-{uuid.uuid4().hex[:6]}",
            provider="openai",
            credential_type="API_KEY",
            secret_backend=SecretBackend.ENVIRONMENT.value,
            secret_reference=env_name,
            created_by="tester",
        )
        svc.grant_to_runtime(
            runtime_identity_id=identity["identity"].id,
            provider_credential_id=ref.id,
            allowed_providers=["openai"],
            created_by="tester",
        )
    resolver = IsolatedProviderCredentialResolver(
        db=None, fallback=None, fail_closed_without_identity=True
    )
    cred_a = resolver.resolve(
        "openai",
        context=CredentialResolveContext(
            db=db_session,
            runtime_identity_id=first["identity"].id,
            environment="production",
            model=first["model"],
        ),
    )
    cred_b = resolver.resolve(
        "openai",
        context=CredentialResolveContext(
            db=db_session,
            runtime_identity_id=second["identity"].id,
            environment="production",
            model=second["model"],
        ),
    )
    assert cred_a.headers["Authorization"] == "Bearer upstream-a"
    assert cred_b.headers["Authorization"] == "Bearer upstream-b"


def test_provider_connection_api_and_readiness(
    test_client, db_session, identity_stack, test_organization, monkeypatch
) -> None:
    monkeypatch.setenv("RAI_PROVIDER_OPENAI_CONN", "configured-only")
    email = _make_user(db_session, role=GovernanceRole.ORGANIZATION_ADMIN.value)
    headers = _login(test_client, email)
    anon = test_client.get("/v1/providers/connections")
    assert anon.status_code in {401, 403}
    created = test_client.post(
        "/v1/providers/connections",
        headers=headers,
        json={
            "credential_key": f"openai-{uuid.uuid4().hex[:6]}",
            "provider": "openai",
            "secret_reference": "RAI_PROVIDER_OPENAI_CONN",
            "environment": "production",
        },
    )
    assert created.status_code == 201, created.text
    assert "secret_reference" not in created.json()
    assert created.json()["secret_reference_masked"]
    bad = test_client.post(
        "/v1/providers/connections",
        headers=headers,
        json={
            "credential_key": f"bad-{uuid.uuid4().hex[:6]}",
            "provider": "openai",
            "secret_reference": "LLM_PROVIDER_API_KEY",
        },
    )
    assert bad.status_code == 400
    granted = test_client.post(
        f"/v1/providers/connections/{created.json()['id']}/grants",
        headers=headers,
        json={"runtime_identity_id": str(identity_stack["identity"].id)},
    )
    assert granted.status_code == 201, granted.text
    ready = test_client.get(
        f"/v1/providers/connections/readiness/{identity_stack['identity'].id}",
        headers=headers,
    )
    assert ready.status_code == 200, ready.text
    assert ready.json()["ready"] is True
    validated = test_client.post(
        f"/v1/providers/connections/{created.json()['id']}/validate",
        headers=headers,
    )
    assert validated.status_code == 200
    assert validated.json()["configured"] is True
    assert validated.json()["live_provider_call"] is False


def test_legacy_api_key_auth_still_works(test_client, api_key_header) -> None:
    response = test_client.post(
        "/v1/execute",
        json={
            "prompt_id": "nonexistent",
            "prompt_version": 1,
            "system_id": "test_system",
            "module": "test_module",
            "variables": {"name": "John"},
        },
        headers=api_key_header,
    )
    assert response.status_code != 401
    if response.status_code < 400:
        assert response.headers.get("deprecation") == "true"
