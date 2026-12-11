"""RAI-WP17 acceptance: Unified AI gateway (OpenAI-compatible, governed, receipts, cost)."""

from __future__ import annotations

import json
import uuid
from contextlib import nullcontext
from unittest.mock import patch
from uuid import UUID

import httpx
import pytest

from provider_gateway.fakes import UPSTREAM_KEY, StaticResolver, Upstream
from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.provider_gateway.adapters.openai import OpenAIAdapter
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.errors import from_decision
from rai_gateway.provider_gateway.proxy import AdapterRegistry, ProviderProxy
from rai_gateway.provider_gateway.router import router as provider_gateway_router
from rai_gateway.provider_gateway.transport import UpstreamTransport
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.runtime_enforcement.domain import ExecutionSource
from rai_gateway.runtime_enforcement.gateway_action import GatewayDecision
from rai_gateway.runtime_enforcement.repository import RuntimeEnforcementRepository
from rai_gateway.services.llm_controller import app

CHAT_PATH = "/providers/openai/v1/chat/completions"
EMBED_PATH = "/providers/openai/v1/embeddings"


@pytest.fixture()
def wp17_stack(db_session, test_organization) -> dict:
    registry = RegistryService(db_session)
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp17-sys-{suffix}", name="WP17 Gateway", created_by="tester"
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp17-agent-{suffix}",
        name="WP17 Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(agent.id, created_by="tester")
    model_name = f"gpt-wp17-{suffix}"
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
        name="WP17 Runtime",
        created_by="tester",
    )
    issued = CredentialService(db_session).issue_credential(
        identity.id, created_by="tester"
    )
    return {"model_name": model_name, "secret": issued.plaintext_secret}


@pytest.fixture()
def make_wp17_proxy(db_session):
    proxies: list[ProviderProxy] = []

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
        proxies.append(proxy)
        return proxy, upstream

    return _make


def _req(stack, *, body=None, path=CHAT_PATH, headers=None) -> ProxyRequest:
    payload = body if body is not None else {"model": stack["model_name"]}
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    base = {
        "authorization": f"Bearer {stack['secret']}",
        "content-type": "application/json",
    }
    base.update(headers or {})
    return ProxyRequest(method="POST", path=path, headers=base, body=raw)


def _chat_ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "wp17-chat",
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
        },
    )


def _receipt(db_session, response):
    assert response.receipt_id
    receipt = RuntimeEnforcementRepository(db_session).get_receipt(
        UUID(response.receipt_id)
    )
    db_session.refresh(receipt)
    return receipt


async def test_wp17_allow_openai_chat_receipt_and_cost_attribution(
    db_session, wp17_stack, make_wp17_proxy
) -> None:
    """ALLOW: OpenAI-compatible chat is governed, forwarded once, receipt + finops."""
    secret_prompt = "WP17_SECRET_PROMPT_BODY_DO_NOT_PERSIST"
    proxy, upstream = make_wp17_proxy(_chat_ok)
    response = await proxy.handle(
        _req(
            wp17_stack,
            body={
                "model": wp17_stack["model_name"],
                "messages": [{"role": "user", "content": secret_prompt}],
            },
        ),
        db=db_session,
    )
    assert response.status_code == 200
    assert len(upstream.requests) == 1
    sent = upstream.requests[0]
    assert sent.headers["authorization"] == f"Bearer {UPSTREAM_KEY}"
    assert wp17_stack["secret"] not in json.dumps(dict(sent.headers))

    receipt = _receipt(db_session, response)
    assert receipt.execution_status == "SUCCEEDED"
    assert receipt.execution_source == ExecutionSource.PROVIDER_PROXY.value
    report = receipt.execution_report or {}
    assert report.get("usage", {}).get("total_tokens") == 5
    assert "finops" in report
    assert report["finops"].get("actual_tokens") == 5
    assert report["finops"].get("succeeded") is True
    # Digests only — no prompt body on the receipt
    blob = json.dumps([report, receipt.action_summary, receipt.client_context])
    assert secret_prompt not in blob


async def test_wp17_deny_unregistered_model_no_upstream(
    db_session, wp17_stack, make_wp17_proxy
) -> None:
    proxy, upstream = make_wp17_proxy(_chat_ok)
    response = await proxy.handle(
        _req(wp17_stack, body={"model": "gpt-not-registered-wp17"}),
        db=db_session,
    )
    assert response.status_code == 403
    body = json.loads(response.body)
    assert body["rai"]["decision"] == "DENY"
    assert upstream.requests == []


async def test_wp17_missing_identity_401_no_upstream(
    db_session, wp17_stack, make_wp17_proxy
) -> None:
    proxy, upstream = make_wp17_proxy(_chat_ok)
    response = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers={"content-type": "application/json"},
            body=json.dumps({"model": wp17_stack["model_name"]}).encode(),
        ),
        db=db_session,
    )
    assert response.status_code == 401
    assert upstream.requests == []


async def test_wp17_require_approval_no_upstream(
    db_session, wp17_stack, make_wp17_proxy
) -> None:
    """REQUIRE_APPROVAL must not call the provider."""
    proxy, upstream = make_wp17_proxy(_chat_ok)
    held = GatewayDecision(
        allowed=False,
        decision="REQUIRE_APPROVAL",
        reason_codes=["APPROVAL_REQUIRED"],
        approval_request_id=uuid.uuid4(),
        receipt_id=uuid.uuid4(),
        human_explanation="Approval required for provider call",
    )

    with patch(
        "rai_gateway.runtime_enforcement.gateway.RuntimeGateway.authorize_for_execution",
        return_value=held,
    ):
        response = await proxy.handle(
            _req(
                wp17_stack,
                body={
                    "model": wp17_stack["model_name"],
                    "messages": [{"role": "user", "content": "needs approval"}],
                },
            ),
            db=db_session,
        )

    assert response.status_code == 409
    body = json.loads(response.body)
    assert body["rai"]["decision"] == "REQUIRE_APPROVAL"
    assert body["error"]["code"] == "APPROVAL_REQUIRED"
    assert upstream.requests == []


def test_wp17_require_approval_http_contract() -> None:
    exc = from_decision(
        GatewayDecision(
            allowed=False,
            decision="REQUIRE_APPROVAL",
            reason_codes=["APPROVAL_REQUIRED"],
            approval_request_id=uuid.uuid4(),
        )
    )
    assert exc.status_code == 409
    assert exc.body()["rai"]["decision"] == "REQUIRE_APPROVAL"


async def test_wp17_embeddings_usage_and_finops(
    db_session, wp17_stack, make_wp17_proxy
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [{"embedding": [0.2]}],
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
            },
        )

    proxy, _ = make_wp17_proxy(handler)
    response = await proxy.handle(
        _req(
            wp17_stack,
            path=EMBED_PATH,
            body={"model": wp17_stack["model_name"], "input": "x"},
        ),
        db=db_session,
    )
    assert response.status_code == 200
    receipt = _receipt(db_session, response)
    assert receipt.execution_report["usage"]["input_tokens"] == 2
    assert "finops" in receipt.execution_report


def test_wp17_openai_compatible_routes_mounted() -> None:
    # Router module exposes the catch-all; llm_controller includes that router.
    paths = {
        getattr(route, "path", None)
        for route in provider_gateway_router.routes
        if getattr(route, "path", None)
    }
    assert "/providers/{provider_name}/{api_version}/{path:path}" in paths
    assert any(
        getattr(inc, "original_router", None) is provider_gateway_router
        for inc in app.routes
        if type(inc).__name__ == "_IncludedRouter"
    )
