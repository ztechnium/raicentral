"""RAI-WP20 acceptance: virtual keys, RPM/TPM, revocation, concurrent budgets."""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

from provider_gateway.fakes import StaticResolver, Upstream
from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.provider_gateway.adapters.openai import OpenAIAdapter
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.proxy import AdapterRegistry, ProviderProxy
from rai_gateway.provider_gateway.router import router as provider_gateway_router
from rai_gateway.provider_gateway.transport import UpstreamTransport
from rai_gateway.provider_gateway.virtual_keys.service import (
    VirtualKeyError,
    VirtualKeyService,
)
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.services.llm_controller import app

CHAT_PATH = "/providers/openai/v1/chat/completions"


@pytest.fixture()
def wp20_stack(db_session, test_organization) -> dict:
    registry = RegistryService(db_session)
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp20-sys-{suffix}", name="WP20", created_by="tester"
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp20-agent-{suffix}",
        name="WP20 Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(agent.id, created_by="tester")

    model_name = f"gpt-wp20-{suffix}"
    other_model = f"gpt-wp20-other-{suffix}"
    for name in (model_name, other_model):
        model = registry.create_model_resource(
            scope="PLATFORM",
            allow_platform=True,
            provider="openai",
            model_name=name,
        )
        registry.add_version_dependency(
            version.id, resource_type="model", resource_id=model.id
        )
    for status in (AgentVersionStatus.UNDER_REVIEW, AgentVersionStatus.APPROVED):
        registry.transition_agent_version(version.id, status.value, updated_by="tester")

    identity = RuntimeIdentityService(db_session).create_runtime_identity(
        agent_id=agent.id,
        agent_version_id=version.id,
        name="WP20 Runtime",
        created_by="tester",
        environment="production",
    )
    issued_rt = CredentialService(db_session).issue_credential(
        identity.id, created_by="tester"
    )
    vk_svc = VirtualKeyService(db_session)
    return {
        "model": model_name,
        "other_model": other_model,
        "identity": identity,
        "rt_secret": issued_rt.plaintext_secret,
        "vk_svc": vk_svc,
        "suffix": suffix,
        "db": db_session,
    }


@pytest.fixture()
def make_wp20_proxy(db_session):
    def _make(handler, **kwargs):
        upstream = Upstream(handler)
        client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        transport = UpstreamTransport(client, max_retries=0, backoff_seconds=0)
        proxy = ProviderProxy(
            AdapterRegistry([OpenAIAdapter()]),
            transport=transport,
            credentials=StaticResolver(),
            mode="ENFORCE",
            session_scope=lambda: nullcontext(db_session),
            **kwargs,
        )
        return proxy, upstream

    return _make


def _chat_body(model: str, prompt: str = "hello") -> bytes:
    return json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
        }
    ).encode()


def _ok_upstream(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-wp20",
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


@pytest.mark.asyncio
async def test_wp20_scoped_key_allows_and_blocks_out_of_scope(
    wp20_stack, make_wp20_proxy
) -> None:
    svc: VirtualKeyService = wp20_stack["vk_svc"]
    issued = svc.issue(
        name="scoped",
        runtime_identity_id=wp20_stack["identity"].id,
        created_by="tester",
        allowed_providers=["openai"],
        allowed_models=[wp20_stack["model"]],
        rpm_limit=100,
    )
    proxy, upstream = make_wp20_proxy(_ok_upstream)

    ok = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers={"authorization": f"Bearer {issued.plaintext_secret}"},
            body=_chat_body(wp20_stack["model"]),
        ),
        db=wp20_stack["db"],
    )
    assert ok.status_code == 200, ok.body
    assert len(upstream.requests) == 1

    denied = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers={"authorization": f"Bearer {issued.plaintext_secret}"},
            body=_chat_body(wp20_stack["other_model"]),
        ),
        db=wp20_stack["db"],
    )
    assert denied.status_code == 403
    body = json.loads(denied.body)
    assert body["error"]["code"] == "VIRTUAL_KEY_SCOPE_DENIED"
    assert len(upstream.requests) == 1  # no additional upstream


@pytest.mark.asyncio
async def test_wp20_revoked_and_expired_keys_fail_closed(
    wp20_stack, make_wp20_proxy
) -> None:
    svc: VirtualKeyService = wp20_stack["vk_svc"]
    issued = svc.issue(
        name="revoke-me",
        runtime_identity_id=wp20_stack["identity"].id,
        created_by="tester",
        allowed_models=[wp20_stack["model"]],
    )
    svc.revoke(issued.view.id, reason="rotated", revoked_by="tester")
    proxy, upstream = make_wp20_proxy(_ok_upstream)
    revoked = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers={"x-rai-agent-key": issued.plaintext_secret},
            body=_chat_body(wp20_stack["model"]),
        ),
        db=wp20_stack["db"],
    )
    assert revoked.status_code == 401
    assert len(upstream.requests) == 0

    expired = svc.issue(
        name="expire-me",
        runtime_identity_id=wp20_stack["identity"].id,
        created_by="tester",
        allowed_models=[wp20_stack["model"]],
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    from rai_gateway.models.gateway_virtual_keys import GatewayVirtualKey

    row = wp20_stack["db"].get(GatewayVirtualKey, expired.view.id)
    assert row is not None
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    wp20_stack["db"].commit()
    expired_resp = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers={"authorization": f"Bearer {expired.plaintext_secret}"},
            body=_chat_body(wp20_stack["model"]),
        ),
        db=wp20_stack["db"],
    )
    assert expired_resp.status_code == 401
    assert len(upstream.requests) == 0


def test_wp20_concurrent_rpm_budget(wp20_stack, db_engine) -> None:
    """Concurrent reserve calls must not admit more than rpm_limit."""
    svc: VirtualKeyService = wp20_stack["vk_svc"]
    issued = svc.issue(
        name="rpm",
        runtime_identity_id=wp20_stack["identity"].id,
        created_by="tester",
        rpm_limit=5,
    )
    view = issued.view
    lock = threading.Lock()
    admitted = 0
    denied = 0
    session_local = sessionmaker(bind=db_engine["engine"])

    def attempt() -> str:
        nonlocal admitted, denied
        session = session_local()
        try:
            local = VirtualKeyService(session)
            try:
                local.reserve_limits(view, request_units=1.0, token_units=0.0)
                with lock:
                    admitted += 1
                return "ok"
            except VirtualKeyError as exc:
                assert exc.code == "VIRTUAL_KEY_RPM_EXCEEDED"
                with lock:
                    denied += 1
                return "deny"
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(attempt) for _ in range(20)]
        results = [f.result() for f in as_completed(futures)]

    assert results.count("ok") == 5
    assert admitted == 5
    assert denied == 15


def test_wp20_tpm_and_budget_release_restores_headroom(wp20_stack) -> None:
    svc: VirtualKeyService = wp20_stack["vk_svc"]
    issued = svc.issue(
        name="tpm",
        runtime_identity_id=wp20_stack["identity"].id,
        created_by="tester",
        tpm_limit=100,
        budget_token_limit=100,
        budget_window_seconds=3600,
    )
    view = issued.view
    reservation = svc.reserve_limits(view, request_units=0.0, token_units=80.0)
    with pytest.raises(VirtualKeyError) as exc:
        svc.reserve_limits(view, request_units=0.0, token_units=30.0)
    assert exc.value.code in {"VIRTUAL_KEY_TPM_EXCEEDED", "VIRTUAL_KEY_BUDGET_EXCEEDED"}

    svc.release_limits(reservation)
    # Headroom restored after release.
    second = svc.reserve_limits(view, request_units=0.0, token_units=90.0)
    svc.settle_limits(second, actual_tokens=50.0)
    snap = svc.usage_snapshot(view.id)
    assert snap["current_window"]["tokens"]["usage"] == 50.0


def test_wp20_api_issue_list_revoke_no_secret_leak(wp20_stack) -> None:
    svc: VirtualKeyService = wp20_stack["vk_svc"]
    issued = svc.issue(
        name=f"api-{wp20_stack['suffix']}",
        runtime_identity_id=wp20_stack["identity"].id,
        created_by="tester",
        allowed_providers=["openai"],
        allowed_models=[wp20_stack["model"]],
        rpm_limit=10,
    )
    assert issued.plaintext_secret.startswith("rai_vk_")
    listed = [k.to_dict() for k in svc.list_keys()]
    assert all("plaintext_secret" not in item for item in listed)
    got = svc.get(issued.view.id).to_dict()
    assert "plaintext_secret" not in got
    assert got["key_prefix"].startswith("rai_vk_")

    revoked = svc.revoke(issued.view.id, reason="test", revoked_by="tester")
    assert revoked.status.value == "REVOKED"
    again = svc.revoke(issued.view.id, reason="again")
    assert again.status.value == "REVOKED"

    flat: set[str | None] = set()
    for route in provider_gateway_router.routes:
        flat.add(getattr(route, "path", None))
        nested = getattr(route, "routes", None) or getattr(
            getattr(route, "original_router", None), "routes", None
        )
        if nested:
            for child in nested:
                flat.add(getattr(child, "path", None))
    assert any(
        p and p.startswith("/v1/providers/virtual-keys")
        for p in flat
        if isinstance(p, str)
    )
    assert any(
        getattr(inc, "original_router", None) is provider_gateway_router
        for inc in app.routes
        if type(inc).__name__ == "_IncludedRouter"
    )


@pytest.mark.asyncio
async def test_wp20_runtime_credential_regression(wp20_stack, make_wp20_proxy) -> None:
    """Existing rai_rt_ credentials must keep working (WP17 regression)."""
    proxy, upstream = make_wp20_proxy(_ok_upstream)
    resp = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers={"authorization": f"Bearer {wp20_stack['rt_secret']}"},
            body=_chat_body(wp20_stack["model"]),
        ),
        db=wp20_stack["db"],
    )
    assert resp.status_code == 200
    assert len(upstream.requests) == 1
