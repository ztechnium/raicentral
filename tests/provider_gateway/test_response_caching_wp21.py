"""RAI-WP21 acceptance: exact/semantic cache, TTL, policy revalidation, tenant isolation."""

from __future__ import annotations

import json
import time
import uuid
from contextlib import nullcontext

import httpx
import pytest

from provider_gateway.fakes import StaticResolver, Upstream, finish_background
from rai_gateway.core.config import settings
from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.provider_gateway.adapters.openai import OpenAIAdapter
from rai_gateway.provider_gateway.caching.domain import policy_fingerprint
from rai_gateway.provider_gateway.caching.embeddings import (
    cosine_similarity,
    embed_text,
    tokenize,
)
from rai_gateway.provider_gateway.caching.service import GatewayCacheService
from rai_gateway.provider_gateway.caching.store import response_cache_store
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.proxy import AdapterRegistry, ProviderProxy
from rai_gateway.provider_gateway.transport import UpstreamTransport
from rai_gateway.provider_gateway.virtual_keys.service import VirtualKeyService
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.runtime_enforcement.gateway_action import GatewayDecision
from rai_gateway.tenancy.context import tenant_scope
from rai_gateway.tenancy.service import create_tenant, ensure_default_tenant

CHAT_PATH = "/providers/openai/v1/chat/completions"


@pytest.fixture(autouse=True)
def _reset_cache():
    response_cache_store.reset_for_tests()
    yield
    response_cache_store.reset_for_tests()


@pytest.fixture()
def wp21_stack(db_session, test_organization) -> dict:
    registry = RegistryService(db_session)
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp21-sys-{suffix}", name="WP21", created_by="tester"
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp21-agent-{suffix}",
        name="WP21 Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(agent.id, created_by="tester")

    model_name = f"gpt-wp21-{suffix}"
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
        name="WP21 Runtime",
        created_by="tester",
        environment="production",
    )
    issued_rt = CredentialService(db_session).issue_credential(
        identity.id, created_by="tester"
    )
    tenant = ensure_default_tenant(db_session)
    return {
        "model": model_name,
        "identity": identity,
        "rt_secret": issued_rt.plaintext_secret,
        "tenant": tenant,
        "db": db_session,
        "suffix": suffix,
    }


@pytest.fixture()
def make_wp21_proxy(db_session):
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


def _chat_body(model: str, prompt: str = "hello", **extra) -> bytes:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        **extra,
    }
    return json.dumps(payload).encode()


def _ok_upstream(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-wp21",
            "choices": [{"message": {"role": "assistant", "content": "cached-ok"}}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
        },
    )


@pytest.mark.asyncio
async def test_wp21_exact_hit_skips_upstream(wp21_stack, make_wp21_proxy) -> None:
    proxy, upstream = make_wp21_proxy(_ok_upstream)
    headers = {"authorization": f"Bearer {wp21_stack['rt_secret']}"}
    body = _chat_body(wp21_stack["model"], "exact prompt one")

    first = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert first.status_code == 200
    assert len(upstream.requests) == 1
    assert first.headers.get("x-rai-cache") is None

    second = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert second.status_code == 200
    assert len(upstream.requests) == 1
    assert second.headers.get("x-rai-cache") == "exact"
    assert b"cached-ok" in (second.body or b"")


@pytest.mark.asyncio
async def test_wp21_semantic_hit_near_duplicate(
    wp21_stack, make_wp21_proxy, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "provider_gateway_semantic_cache_enabled", True)
    proxy, upstream = make_wp21_proxy(_ok_upstream)
    headers = {"authorization": f"Bearer {wp21_stack['rt_secret']}"}
    base = (
        "Explain the capital city of France in one short sentence for a geography quiz"
    )
    near = (
        "Explain the capital city of France in one short sentence for a geography quiz."
    )

    first = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers=headers,
            body=_chat_body(wp21_stack["model"], base),
        ),
        db=wp21_stack["db"],
    )
    assert first.status_code == 200
    assert len(upstream.requests) == 1

    second = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers=headers,
            body=_chat_body(wp21_stack["model"], near),
        ),
        db=wp21_stack["db"],
    )
    assert second.status_code == 200
    assert len(upstream.requests) == 1
    assert second.headers.get("x-rai-cache") == "semantic"


_LONG = "You are a careful assistant for the finance team. " * 6


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first_prompt", "second_prompt"),
    [
        ("وافق على الطلب رقم 100", "ارفض الطلب رقم 100"),
        (_LONG + "approve order 10", _LONG + "reject order 10"),
        (_LONG + "refund 100", _LONG + "refund 900"),
    ],
)
async def test_wp21_similar_prompts_never_share_an_answer_by_default(
    wp21_stack, make_wp21_proxy, first_prompt, second_prompt
) -> None:
    proxy, upstream = make_wp21_proxy(_ok_upstream)
    headers = {"authorization": f"Bearer {wp21_stack['rt_secret']}"}
    for prompt in (first_prompt, second_prompt):
        response = await proxy.handle(
            ProxyRequest(
                method="POST",
                path=CHAT_PATH,
                headers=headers,
                body=_chat_body(wp21_stack["model"], prompt),
            ),
            db=wp21_stack["db"],
        )
        assert response.status_code == 200
        assert response.headers.get("x-rai-cache") is None
    assert len(upstream.requests) == 2


def test_wp21_embeddings_see_every_script() -> None:
    assert tokenize("وافق على الطلب") != tokenize("ارفض الطلب")
    assert len(tokenize("وافق على الطلب رقم 100")) == 5
    assert tokenize("وَافِق") == tokenize("وافق")
    approve = embed_text("وافق على الطلب رقم 100")
    reject = embed_text("ارفض الطلب رقم 100")
    assert cosine_similarity(approve, reject) < 0.92


@pytest.mark.asyncio
async def test_wp21_ttl_expiry_misses(wp21_stack, make_wp21_proxy, monkeypatch) -> None:
    monkeypatch.setattr(
        "rai_gateway.core.config.settings.provider_gateway_response_cache_ttl_seconds",
        1,
    )
    proxy, upstream = make_wp21_proxy(_ok_upstream)
    headers = {"authorization": f"Bearer {wp21_stack['rt_secret']}"}
    body = _chat_body(wp21_stack["model"], "ttl prompt")

    await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert len(upstream.requests) == 1
    time.sleep(1.1)
    again = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert again.status_code == 200
    assert len(upstream.requests) == 2
    assert again.headers.get("x-rai-cache") is None


@pytest.mark.asyncio
async def test_wp21_policy_revalidation_and_epoch(wp21_stack, make_wp21_proxy) -> None:
    proxy, upstream = make_wp21_proxy(_ok_upstream)
    headers = {"authorization": f"Bearer {wp21_stack['rt_secret']}"}
    body = _chat_body(wp21_stack["model"], "revalidate prompt")

    await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert len(upstream.requests) == 1

    GatewayCacheService(wp21_stack["db"]).bump_epoch()

    again = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert again.status_code == 200
    assert len(upstream.requests) == 2
    assert again.headers.get("x-rai-cache") is None


def test_wp21_policy_fingerprint_changes() -> None:
    a = GatewayDecision(
        allowed=True,
        decision="ALLOW",
        policy_version="v1",
        authority_snapshot_id="snap-1",
    )
    b = GatewayDecision(
        allowed=True,
        decision="ALLOW",
        policy_version="v2",
        authority_snapshot_id="snap-1",
    )
    assert policy_fingerprint(a) != policy_fingerprint(b)


@pytest.mark.asyncio
async def test_wp21_cross_tenant_no_leak(wp21_stack, make_wp21_proxy) -> None:
    db = wp21_stack["db"]
    other = create_tenant(
        db,
        slug=f"wp21-other-{wp21_stack['suffix']}",
        name="Other Tenant",
    )
    proxy, upstream = make_wp21_proxy(_ok_upstream)
    headers = {"authorization": f"Bearer {wp21_stack['rt_secret']}"}
    body = _chat_body(wp21_stack["model"], "tenant isolation prompt")

    with tenant_scope(tenant_id=wp21_stack["tenant"].id, tenant_slug="default"):
        first = await proxy.handle(
            ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
            db=db,
        )
    assert first.status_code == 200
    assert len(upstream.requests) == 1

    with tenant_scope(tenant_id=other.id, tenant_slug=other.slug):
        second = await proxy.handle(
            ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
            db=db,
        )
    assert second.status_code == 200
    # Foreign tenant must miss and call upstream again.
    assert len(upstream.requests) == 2
    assert second.headers.get("x-rai-cache") is None


@pytest.mark.asyncio
async def test_wp21_streaming_not_cached(wp21_stack, make_wp21_proxy) -> None:
    def stream_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b'data: {"choices":[{"delta":{"content":"x"}}]}\n\ndata: [DONE]\n\n',
        )

    proxy, upstream = make_wp21_proxy(stream_handler)
    headers = {"authorization": f"Bearer {wp21_stack['rt_secret']}"}
    body = _chat_body(wp21_stack["model"], "stream me", stream=True)

    first = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert first.status_code == 200
    assert first.stream is not None
    # consume stream
    chunks = []
    async for chunk in first.stream:
        chunks.append(chunk)
    await finish_background(proxy)
    assert len(upstream.requests) == 1

    second = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert second.stream is not None
    async for _ in second.stream:
        pass
    await finish_background(proxy)
    assert len(upstream.requests) == 2


@pytest.mark.asyncio
async def test_wp21_virtual_key_rpm_applies_on_cache_hits(
    wp21_stack, make_wp21_proxy
) -> None:
    vk = VirtualKeyService(wp21_stack["db"]).issue(
        name="cache-rpm",
        runtime_identity_id=wp21_stack["identity"].id,
        created_by="tester",
        allowed_providers=["openai"],
        allowed_models=[wp21_stack["model"]],
        rpm_limit=2,
    )
    proxy, upstream = make_wp21_proxy(_ok_upstream)
    headers = {"authorization": f"Bearer {vk.plaintext_secret}"}
    body = _chat_body(wp21_stack["model"], "vk cache rpm")

    r1 = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert r1.status_code == 200
    r2 = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert r2.status_code == 200
    assert r2.headers.get("x-rai-cache") == "exact"
    assert len(upstream.requests) == 1

    r3 = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp21_stack["db"],
    )
    assert r3.status_code == 429
    assert len(upstream.requests) == 1


def test_wp21_cache_policy_api_roundtrip(wp21_stack) -> None:
    svc = GatewayCacheService(wp21_stack["db"])
    view = svc.upsert_policy(
        tenant_id=wp21_stack["tenant"].id,
        ttl_seconds=120,
        semantic_threshold=0.95,
        exact_enabled=True,
        semantic_enabled=False,
    )
    assert view.ttl_seconds == 120
    assert view.semantic_enabled is False
    loaded = svc.get_policy(wp21_stack["tenant"].id)
    assert loaded.ttl_seconds == 120
    invalidated = svc.invalidate(tenant_id=wp21_stack["tenant"].id)
    assert invalidated["scope"] == "tenant"
