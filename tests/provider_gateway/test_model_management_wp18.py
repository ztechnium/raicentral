"""RAI-WP18 acceptance: cross-provider model management."""

from __future__ import annotations

import uuid

import httpx
import pytest

from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.provider_gateway.credentials.service import ProviderCredentialService
from rai_gateway.provider_gateway.model_management.domain import (
    AllowlistEffect,
    HealthStatus,
)
from rai_gateway.provider_gateway.model_management.service import ModelManagementService
from rai_gateway.provider_gateway.router import router as provider_gateway_router
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.services.llm_controller import app


@pytest.fixture()
def wp18_stack(db_session, test_organization) -> dict:
    registry = RegistryService(db_session)
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp18-sys-{suffix}", name="WP18", created_by="tester"
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp18-agent-{suffix}",
        name="WP18 Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(agent.id, created_by="tester")
    model_name = f"gpt-wp18-{suffix}"
    model = registry.create_model_resource(
        scope="PLATFORM",
        allow_platform=True,
        provider="openai",
        model_name=model_name,
    )
    registry.add_version_dependency(
        version.id, resource_type="model", resource_id=model.id
    )
    for status in (AgentVersionStatus.UNDER_REVIEW, AgentVersionStatus.APPROVED):
        registry.transition_agent_version(version.id, status.value, updated_by="tester")
    identity = RuntimeIdentityService(db_session).create_runtime_identity(
        agent_id=agent.id,
        agent_version_id=version.id,
        name="WP18 Runtime",
        created_by="tester",
    )
    CredentialService(db_session).issue_credential(identity.id, created_by="tester")
    return {
        "model": model,
        "model_name": model_name,
        "identity": identity,
        "svc": ModelManagementService(db_session),
    }


def test_wp18_list_providers_includes_adapters(db_session) -> None:
    providers = ModelManagementService(db_session).list_providers()
    names = {p.provider for p in providers}
    assert "openai" in names
    assert "anthropic" in names
    openai = next(p for p in providers if p.provider == "openai")
    assert openai.adapter_registered is True


def test_wp18_residency_update_and_list(wp18_stack) -> None:
    svc: ModelManagementService = wp18_stack["svc"]
    entry = svc.update_residency(
        wp18_stack["model"].id,
        region="eu-west-1",
        data_residency="EU",
    )
    assert entry.region == "eu-west-1"
    assert entry.data_residency == "EU"
    listed = svc.list_models(provider="openai")
    match = next(m for m in listed if m.id == wp18_stack["model"].id)
    assert match.data_residency == "EU"


def test_wp18_allowlist_and_residency_negative(db_session, wp18_stack) -> None:
    svc: ModelManagementService = wp18_stack["svc"]
    svc.update_residency(wp18_stack["model"].id, data_residency="EU")

    allow = svc.evaluate_allowlist(
        provider="openai",
        model_name=wp18_stack["model_name"],
        required_residency="EU",
    )
    assert allow.effect == AllowlistEffect.ALLOW

    deny_residency = svc.evaluate_allowlist(
        provider="openai",
        model_name=wp18_stack["model_name"],
        required_residency="US",
    )
    assert deny_residency.effect == AllowlistEffect.DENY
    assert "RESIDENCY_MISMATCH" in deny_residency.reason_codes

    deny_unknown = svc.evaluate_allowlist(
        provider="openai", model_name="not-a-real-model"
    )
    assert deny_unknown.effect == AllowlistEffect.DENY
    assert "MODEL_NOT_REGISTERED" in deny_unknown.reason_codes

    # Grant with explicit allowlist that omits this model → DENY
    creds = ProviderCredentialService(db_session)
    ref = creds.create_credential_ref(
        credential_key=f"wp18-{uuid.uuid4().hex[:8]}",
        provider="openai",
        credential_type="api_key",
        secret_backend="env",
        secret_reference="OPENAI_API_KEY",
        created_by="tester",
    )
    creds.grant_to_runtime(
        runtime_identity_id=wp18_stack["identity"].id,
        provider_credential_id=ref.id,
        allowed_providers=["openai"],
        allowed_models=["other-model-only"],
        created_by="tester",
    )
    deny_grant = svc.evaluate_allowlist(
        provider="openai",
        model_name=wp18_stack["model_name"],
        runtime_identity_id=wp18_stack["identity"].id,
    )
    assert deny_grant.effect == AllowlistEffect.DENY
    assert "MODEL_NOT_ALLOWLISTED" in deny_grant.reason_codes


def test_wp18_inactive_model_denied(db_session, wp18_stack) -> None:
    model = wp18_stack["model"]
    model.status = "INACTIVE"
    db_session.commit()
    decision = wp18_stack["svc"].evaluate_allowlist(
        provider="openai", model_name=wp18_stack["model_name"]
    )
    assert decision.effect == AllowlistEffect.DENY
    assert "MODEL_INACTIVE" in decision.reason_codes


def test_wp18_health_check_with_mock_transport(wp18_stack, monkeypatch) -> None:
    from rai_gateway.core.config import settings

    monkeypatch.setattr(
        settings,
        "provider_gateway_outbound_allowlist",
        "upstream.test,api.openai.com",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in {k.lower() for k in request.headers.keys()}
        return httpx.Response(200, json={"data": []})

    transport = httpx.MockTransport(handler)
    report = wp18_stack["svc"].check_provider_health(
        "openai",
        transport=transport,
        probe_urls={"openai": "https://api.openai.com/v1/models"},
    )
    assert report.status == HealthStatus.HEALTHY
    assert report.checked_models >= 1
    # Refresh model health persistence
    listed = wp18_stack["svc"].list_models(provider="openai")
    match = next(m for m in listed if m.id == wp18_stack["model"].id)
    assert match.health_status == HealthStatus.HEALTHY.value


def test_wp18_catalog_routes_mounted() -> None:
    paths = {
        getattr(route, "path", None)
        for route in provider_gateway_router.routes
        if getattr(route, "path", None)
    }
    # Nested include may wrap; also accept walking original router
    flat = set(paths)
    for route in provider_gateway_router.routes:
        nested = getattr(route, "routes", None) or getattr(
            getattr(route, "original_router", None), "routes", None
        )
        if nested:
            for child in nested:
                flat.add(getattr(child, "path", None))
    assert any(
        p and p.startswith("/v1/providers/catalog") for p in flat if isinstance(p, str)
    )
    assert any(
        getattr(inc, "original_router", None) is provider_gateway_router
        for inc in app.routes
        if type(inc).__name__ == "_IncludedRouter"
    )
