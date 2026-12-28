"""RAI-WP22 acceptance: safe streaming, cancel, modality validation, usage settlement."""

from __future__ import annotations

import json
import uuid
from contextlib import nullcontext

import httpx
import pytest

from provider_gateway.fakes import StaticResolver, Upstream, finish_background
from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.provider_gateway.adapters.openai import OpenAIAdapter
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.multimodal import validate_modalities
from rai_gateway.provider_gateway.proxy import AdapterRegistry, ProviderProxy
from rai_gateway.provider_gateway.transport import UpstreamTransport
from rai_gateway.provider_gateway.virtual_keys.service import VirtualKeyService
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.runtime_enforcement.repository import RuntimeEnforcementRepository

CHAT_PATH = "/providers/openai/v1/chat/completions"


def _receipt(db_session, response):
    return RuntimeEnforcementRepository(db_session).get_receipt(
        uuid.UUID(response.receipt_id)
    )


@pytest.fixture()
def wp22_stack(db_session, test_organization) -> dict:
    registry = RegistryService(db_session)
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp22-sys-{suffix}", name="WP22", created_by="tester"
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp22-agent-{suffix}",
        name="WP22 Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(agent.id, created_by="tester")
    model_name = f"gpt-wp22-{suffix}"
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
        name="WP22 Runtime",
        created_by="tester",
        environment="production",
    )
    issued = CredentialService(db_session).issue_credential(
        identity.id, created_by="tester"
    )
    return {
        "model": model_name,
        "identity": identity,
        "rt_secret": issued.plaintext_secret,
        "db": db_session,
        "suffix": suffix,
    }


@pytest.fixture()
def make_wp22_proxy(db_session):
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


def _stream_body(model: str, prompt: str = "stream hello", **extra) -> bytes:
    payload = {
        "model": model,
        "stream": True,
        "messages": [{"role": "user", "content": prompt}],
        **extra,
    }
    return json.dumps(payload).encode()


def _sse_with_usage() -> bytes:
    return (
        b'data: {"id":"chatcmpl-1","choices":[{"delta":{"content":"Hi"}}]}\n\n'
        b'data: {"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
        b"data: [DONE]\n\n"
    )


def _stream_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=_sse_with_usage(),
    )


@pytest.mark.asyncio
async def test_wp22_stream_completes_with_lifecycle_and_usage(
    wp22_stack, make_wp22_proxy
) -> None:
    proxy, upstream = make_wp22_proxy(_stream_handler)
    headers = {"authorization": f"Bearer {wp22_stack['rt_secret']}"}
    resp = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers=headers,
            body=_stream_body(wp22_stack["model"]),
        ),
        db=wp22_stack["db"],
    )
    assert resp.status_code == 200
    assert resp.stream is not None
    chunks = b"".join([c async for c in resp.stream])
    await finish_background(proxy)
    assert b"Hi" in chunks
    assert len(upstream.requests) == 1

    receipt = _receipt(wp22_stack["db"], resp)
    wp22_stack["db"].refresh(receipt)
    report = receipt.execution_report or {}
    assert report.get("outcome") == "completed"
    assert report.get("usage", {}).get("total_tokens") == 7
    lifecycle = report.get("stream_lifecycle") or {}
    assert "REQUEST_ACCEPTED" in lifecycle.get("phases", [])
    assert "STREAM_COMPLETED" in lifecycle.get("phases", [])


@pytest.mark.asyncio
async def test_wp22_gateway_cancel_mid_stream(wp22_stack, make_wp22_proxy) -> None:
    def slow_stream(request: httpx.Request) -> httpx.Response:
        async def gen():
            yield b'data: {"choices":[{"delta":{"content":"A"}}]}\n\n'
            yield b'data: {"choices":[{"delta":{"content":"B"}}]}\n\n'
            yield (
                b'data: {"usage":{"prompt_tokens":1,"completion_tokens":1,'
                b'"total_tokens":2}}\n\n'
            )
            yield b"data: [DONE]\n\n"

        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=gen()
        )

    proxy, upstream = make_wp22_proxy(slow_stream)
    headers = {"authorization": f"Bearer {wp22_stack['rt_secret']}"}
    resp = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers=headers,
            body=_stream_body(wp22_stack["model"], "cancel me"),
        ),
        db=wp22_stack["db"],
    )
    assert resp.stream_cancel is not None
    collected = []
    async for chunk in resp.stream:
        collected.append(chunk)
        resp.stream_cancel.cancel("test_cancel")
    assert collected  # at least first chunk
    assert len(upstream.requests) == 1

    receipt = _receipt(wp22_stack["db"], resp)
    wp22_stack["db"].refresh(receipt)
    report = receipt.execution_report or {}
    assert report.get("outcome") == "cancelled"
    lifecycle = report.get("stream_lifecycle") or {}
    assert lifecycle.get("gateway_cancelled") is True
    assert "STREAM_CANCELLED" in lifecycle.get("phases", [])


@pytest.mark.asyncio
async def test_wp22_disallowed_modality_no_upstream(
    wp22_stack, make_wp22_proxy
) -> None:
    proxy, upstream = make_wp22_proxy(_stream_handler)
    headers = {"authorization": f"Bearer {wp22_stack['rt_secret']}"}
    body = json.dumps(
        {
            "model": wp22_stack["model"],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "see this"},
                        {
                            "type": "video_url",
                            "video_url": {"url": "https://example.com/x.mp4"},
                        },
                    ],
                }
            ],
        }
    ).encode()
    resp = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp22_stack["db"],
    )
    assert resp.status_code == 400
    assert resp.gateway_generated is True
    payload = json.loads(resp.body or b"{}")
    assert payload.get("error", {}).get("code") == "MODALITY_NOT_ALLOWED" or (
        "MODALITY_NOT_ALLOWED" in json.dumps(payload)
    )
    assert upstream.requests == []


@pytest.mark.asyncio
async def test_wp22_allowed_image_url_reaches_upstream(
    wp22_stack, make_wp22_proxy
) -> None:
    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-img",
                "choices": [{"message": {"role": "assistant", "content": "img-ok"}}],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 3,
                    "total_tokens": 23,
                },
            },
        )

    proxy, upstream = make_wp22_proxy(ok)
    headers = {"authorization": f"Bearer {wp22_stack['rt_secret']}"}
    body = json.dumps(
        {
            "model": wp22_stack["model"],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "describe"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://example.com/a.png"},
                        },
                    ],
                }
            ],
        }
    ).encode()
    resp = await proxy.handle(
        ProxyRequest(method="POST", path=CHAT_PATH, headers=headers, body=body),
        db=wp22_stack["db"],
    )
    assert resp.status_code == 200
    assert len(upstream.requests) == 1
    assert b"img-ok" in (resp.body or b"")


@pytest.mark.asyncio
async def test_wp22_stream_settles_virtual_key_tpm(wp22_stack, make_wp22_proxy) -> None:
    from rai_gateway.models.gateway_virtual_keys import GatewayVirtualKeyUsageWindow

    vk = VirtualKeyService(wp22_stack["db"]).issue(
        name="stream-tpm",
        runtime_identity_id=wp22_stack["identity"].id,
        created_by="tester",
        allowed_providers=["openai"],
        allowed_models=[wp22_stack["model"]],
        tpm_limit=10_000,
    )
    proxy, upstream = make_wp22_proxy(_stream_handler)
    headers = {"authorization": f"Bearer {vk.plaintext_secret}"}

    resp = await proxy.handle(
        ProxyRequest(
            method="POST",
            path=CHAT_PATH,
            headers=headers,
            body=_stream_body(wp22_stack["model"], "tpm settle"),
        ),
        db=wp22_stack["db"],
    )
    assert resp.stream is not None
    async for _ in resp.stream:
        pass
    await finish_background(proxy)
    assert len(upstream.requests) == 1

    windows = (
        wp22_stack["db"]
        .query(GatewayVirtualKeyUsageWindow)
        .filter(GatewayVirtualKeyUsageWindow.virtual_key_id == vk.view.id)
        .all()
    )
    token_windows = [w for w in windows if w.metric.lower() == "tokens"]
    assert token_windows
    # Settled to provider-reported total_tokens=7 (not left reserved-only).
    assert any(float(w.usage_value) >= 7.0 for w in token_windows)
    assert all(float(w.reserved_value) == 0.0 for w in token_windows)


def test_wp22_validate_modalities_unit() -> None:
    ok = validate_modalities(
        {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "hi"},
                        {"type": "image_url", "image_url": {"url": "u"}},
                    ],
                }
            ]
        }
    )
    assert ok.allowed
    assert "image_url" in ok.modalities

    bad = validate_modalities(
        {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "video_url", "video_url": {"url": "v"}}],
                }
            ]
        }
    )
    assert not bad.allowed
    assert bad.code == "MODALITY_NOT_ALLOWED"
