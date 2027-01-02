"""RAI-WP19 acceptance: routing, load balancing, circuit breakers, policy-checked fallback."""

from __future__ import annotations

import json
import uuid
from contextlib import nullcontext

import httpx
import pytest

from provider_gateway.fakes import StaticResolver, Upstream
from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.provider_gateway.adapters.openai import OpenAIAdapter
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.proxy import AdapterRegistry, ProviderProxy
from rai_gateway.provider_gateway.router import router as provider_gateway_router
from rai_gateway.provider_gateway.routing.circuit_breaker import CircuitBreakerRegistry
from rai_gateway.provider_gateway.routing.domain import CircuitState, RouteStrategy
from rai_gateway.provider_gateway.routing.service import RoutingError, RoutingService
from rai_gateway.provider_gateway.transport import UpstreamTransport
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.services.llm_controller import app

CHAT_PATH = "/providers/openai/v1/chat/completions"


@pytest.fixture()
def wp19_stack(db_session, test_organization) -> dict:
    registry = RegistryService(db_session)
    suffix = uuid.uuid4().hex[:8]
    system = registry.create_ai_system(
        system_key=f"wp19-sys-{suffix}", name="WP19", created_by="tester"
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="tester")
    agent = registry.create_agent(
        system.id,
        agent_key=f"wp19-agent-{suffix}",
        name="WP19 Agent",
        created_by="tester",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="tester")
    version = registry.create_agent_version(agent.id, created_by="tester")

    primary = f"gpt-wp19-a-{suffix}"
    backup = f"gpt-wp19-b-{suffix}"
    denied = f"gpt-wp19-deny-{suffix}"
    models = {}
    for name in (primary, backup, denied):
        model = registry.create_model_resource(
            scope="PLATFORM",
            allow_platform=True,
            provider="openai",
            model_name=name,
        )
        models[name] = model
        registry.add_version_dependency(
            version.id, resource_type="model", resource_id=model.id
        )
    for status in (AgentVersionStatus.UNDER_REVIEW, AgentVersionStatus.APPROVED):
        registry.transition_agent_version(version.id, status.value, updated_by="tester")

    identity = RuntimeIdentityService(db_session).create_runtime_identity(
        agent_id=agent.id,
        agent_version_id=version.id,
        name="WP19 Runtime",
        created_by="tester",
    )
    issued = CredentialService(db_session).issue_credential(
        identity.id, created_by="tester"
    )
    breakers = CircuitBreakerRegistry()
    svc = RoutingService(db_session, breakers=breakers)
    return {
        "primary": primary,
        "backup": backup,
        "denied": denied,
        "models": models,
        "secret": issued.plaintext_secret,
        "identity": identity,
        "svc": svc,
        "breakers": breakers,
        "suffix": suffix,
    }


@pytest.fixture()
def make_wp19_proxy(db_session):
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


def test_wp19_priority_and_round_robin(wp19_stack) -> None:
    svc: RoutingService = wp19_stack["svc"]
    name = f"prio-{wp19_stack['suffix']}"
    svc.create_profile(
        name=name,
        strategy=RouteStrategy.PRIORITY,
        candidates=[
            {
                "provider": "openai",
                "model_name": wp19_stack["backup"],
                "priority": 20,
            },
            {
                "provider": "openai",
                "model_name": wp19_stack["primary"],
                "priority": 10,
            },
        ],
    )
    first = svc.select(name)
    assert first.selected is not None
    assert first.selected.model_name == wp19_stack["primary"]

    rr = f"rr-{wp19_stack['suffix']}"
    svc.create_profile(
        name=rr,
        strategy=RouteStrategy.ROUND_ROBIN,
        candidates=[
            {"provider": "openai", "model_name": wp19_stack["primary"], "priority": 1},
            {"provider": "openai", "model_name": wp19_stack["backup"], "priority": 1},
        ],
    )
    a = svc.select(rr).selected
    b = svc.select(rr).selected
    assert a is not None and b is not None
    assert {a.model_name, b.model_name} == {
        wp19_stack["primary"],
        wp19_stack["backup"],
    }


def test_wp19_circuit_opens_and_recovers(wp19_stack) -> None:
    svc: RoutingService = wp19_stack["svc"]
    breakers: CircuitBreakerRegistry = wp19_stack["breakers"]
    cand_key = f"openai::{wp19_stack['primary']}"
    assert breakers.state(cand_key) == CircuitState.CLOSED
    for _ in range(3):
        state = breakers.record_failure(cand_key, failure_threshold=3)
    assert state == CircuitState.OPEN
    assert breakers.allow_request(cand_key, recovery_seconds=60.0) is False

    # Force recovery window elapsed relative to opened_at.
    opened_at = float(breakers.snapshot()[cand_key]["opened_at"])
    assert (
        breakers.allow_request(cand_key, recovery_seconds=0.0, now=opened_at + 0.001)
        is True
    )
    assert (
        breakers.state(cand_key, recovery_seconds=0.0, now=opened_at + 0.001)
        == CircuitState.HALF_OPEN
    )
    breakers.record_success(cand_key)
    assert breakers.state(cand_key) == CircuitState.CLOSED

    # Route selection skips OPEN circuits.
    name = f"cb-{wp19_stack['suffix']}"
    svc.create_profile(
        name=name,
        strategy=RouteStrategy.PRIORITY,
        circuit_failure_threshold=2,
        candidates=[
            {
                "provider": "openai",
                "model_name": wp19_stack["primary"],
                "priority": 1,
            },
            {
                "provider": "openai",
                "model_name": wp19_stack["backup"],
                "priority": 2,
            },
        ],
    )
    breakers.record_failure(cand_key, failure_threshold=2)
    breakers.record_failure(cand_key, failure_threshold=2)
    selected = svc.select(name)
    assert selected.selected is not None
    assert selected.selected.model_name == wp19_stack["backup"]


def test_wp19_policy_deny_skips_candidate(wp19_stack, db_session) -> None:
    from rai_gateway.models.registry import ModelResource

    svc: RoutingService = wp19_stack["svc"]
    denied_row = db_session.get(
        ModelResource, wp19_stack["models"][wp19_stack["denied"]].id
    )
    assert denied_row is not None
    denied_row.status = "INACTIVE"
    db_session.commit()

    name = f"deny-{wp19_stack['suffix']}"
    svc.create_profile(
        name=name,
        strategy=RouteStrategy.PRIORITY,
        candidates=[
            {
                "provider": "openai",
                "model_name": wp19_stack["denied"],
                "priority": 1,
            },
            {
                "provider": "openai",
                "model_name": wp19_stack["primary"],
                "priority": 2,
            },
        ],
    )
    result = svc.select(name)
    assert result.selected is not None
    assert result.selected.model_name == wp19_stack["primary"]
    denied_decision = next(
        d for d in result.decisions if d.candidate.model_name == wp19_stack["denied"]
    )
    assert denied_decision.eligible is False
    assert "MODEL_INACTIVE" in denied_decision.reason_codes


def test_wp19_inactive_route_negative(wp19_stack) -> None:
    svc: RoutingService = wp19_stack["svc"]
    name = f"off-{wp19_stack['suffix']}"
    svc.create_profile(
        name=name,
        strategy=RouteStrategy.PRIORITY,
        status="INACTIVE",
        candidates=[
            {
                "provider": "openai",
                "model_name": wp19_stack["primary"],
                "priority": 1,
            }
        ],
    )
    with pytest.raises(RoutingError) as exc:
        svc.select(name)
    assert exc.value.code == "ROUTE_INACTIVE"

    with pytest.raises(RoutingError) as exc2:
        svc.select("missing-route-xyz")
    assert exc2.value.code == "ROUTE_NOT_FOUND"


@pytest.mark.asyncio
async def test_wp19_fallback_after_upstream_5xx(
    wp19_stack, make_wp19_proxy, db_session
) -> None:
    from rai_gateway.provider_gateway.routing.circuit_breaker import circuit_breakers

    circuit_breakers.reset()
    svc = RoutingService(db_session)  # uses process-local circuit_breakers
    name = f"fb-{wp19_stack['suffix']}"
    svc.create_profile(
        name=name,
        strategy=RouteStrategy.PRIORITY,
        circuit_failure_threshold=1,
        candidates=[
            {
                "provider": "openai",
                "model_name": wp19_stack["primary"],
                "priority": 1,
            },
            {
                "provider": "openai",
                "model_name": wp19_stack["backup"],
                "priority": 2,
            },
        ],
    )

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        model = payload.get("model")
        seen.append(model)
        if model == wp19_stack["primary"]:
            return httpx.Response(503, json={"error": "down"})
        return httpx.Response(
            200,
            json={
                "id": "chat-fb",
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                },
            },
        )

    proxy, _ = make_wp19_proxy(handler)
    body = json.dumps(
        {
            "model": wp19_stack["primary"],
            "messages": [{"role": "user", "content": "hi"}],
        }
    ).encode()
    req = ProxyRequest(
        method="POST",
        path=CHAT_PATH,
        headers={
            "authorization": f"Bearer {wp19_stack['secret']}",
            "content-type": "application/json",
            "x-rai-route": name,
        },
        body=body,
    )
    resp = await proxy.handle(req, db=db_session)

    assert resp.status_code == 200
    assert wp19_stack["primary"] in seen
    assert wp19_stack["backup"] in seen
    circuit_breakers.reset()


def test_wp19_routing_api_evaluate(wp19_stack) -> None:
    svc: RoutingService = wp19_stack["svc"]
    name = f"api-{wp19_stack['suffix']}"
    svc.create_profile(
        name=name,
        strategy=RouteStrategy.WEIGHTED,
        candidates=[
            {
                "provider": "openai",
                "model_name": wp19_stack["primary"],
                "weight": 5,
                "priority": 1,
            },
            {
                "provider": "openai",
                "model_name": wp19_stack["backup"],
                "weight": 1,
                "priority": 2,
            },
        ],
    )
    result = svc.select(name)
    body = result.to_dict()
    assert body["selected"] is not None
    assert "provider" in body["selected"]
    dumped = json.dumps(body).lower()
    assert "plaintext" not in dumped
    assert "api_key" not in dumped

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
        p and p.startswith("/v1/providers/routing") for p in flat if isinstance(p, str)
    )
    assert any(
        getattr(inc, "original_router", None) is provider_gateway_router
        for inc in app.routes
        if type(inc).__name__ == "_IncludedRouter"
    )

    with pytest.raises(RoutingError) as exc:
        svc.select("no-such-route")
    assert exc.value.code == "ROUTE_NOT_FOUND"


@pytest.mark.asyncio
async def test_wp19_fallback_after_upstream_429_respects_retry_after(
    wp19_stack, make_wp19_proxy, db_session
) -> None:
    from rai_gateway.provider_gateway.routing.circuit_breaker import circuit_breakers

    circuit_breakers.reset()
    svc = RoutingService(db_session)
    name = f"fb429-{wp19_stack['suffix']}"
    svc.create_profile(
        name=name,
        strategy=RouteStrategy.PRIORITY,
        circuit_failure_threshold=1,
        candidates=[
            {
                "provider": "openai",
                "model_name": wp19_stack["primary"],
                "priority": 1,
            },
            {
                "provider": "openai",
                "model_name": wp19_stack["backup"],
                "priority": 2,
            },
        ],
    )

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        model = payload.get("model")
        seen.append(model)
        if model == wp19_stack["primary"]:
            return httpx.Response(
                429,
                headers={"Retry-After": "0"},
                json={"error": "rate_limited"},
            )
        return httpx.Response(
            200,
            json={
                "id": "chat-fb429",
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                },
            },
        )

    # Even with transport retries enabled, route fallback tries primary once
    # (max_retries=0 when another eligible candidate exists) and opens the circuit.
    upstream = Upstream(handler)
    client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    transport = UpstreamTransport(client, max_retries=2, backoff_seconds=5.0)
    proxy = ProviderProxy(
        AdapterRegistry([OpenAIAdapter()]),
        transport=transport,
        credentials=StaticResolver(),
        mode="ENFORCE",
        session_scope=lambda: nullcontext(db_session),
    )

    body = json.dumps(
        {
            "model": wp19_stack["primary"],
            "messages": [{"role": "user", "content": "hi"}],
        }
    ).encode()
    req = ProxyRequest(
        method="POST",
        path=CHAT_PATH,
        headers={
            "authorization": f"Bearer {wp19_stack['secret']}",
            "content-type": "application/json",
            "x-rai-route": name,
        },
        body=body,
    )
    resp = await proxy.handle(req, db=db_session)
    assert resp.status_code == 200
    assert seen == [wp19_stack["primary"], wp19_stack["backup"]]
    assert (
        circuit_breakers.state(f"openai::{wp19_stack['primary']}")
        == CircuitState.OPEN
    )

    # Standalone retry honors numeric Retry-After: 0 without sleeping 5s.
    attempts = {"n": 0}

    def retry_handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(
                429, headers={"Retry-After": "0"}, json={"error": "slow down"}
            )
        return httpx.Response(200, json={"ok": True})

    retry_client = httpx.AsyncClient(transport=httpx.MockTransport(retry_handler))
    retry_transport = UpstreamTransport(retry_client, max_retries=1, backoff_seconds=5.0)
    res = await retry_transport.send("POST", "https://example.invalid/v1", {}, b"{}")
    assert res.status_code == 200
    assert attempts["n"] == 2
    await retry_transport.aclose()
    await transport.aclose()
    circuit_breakers.reset()
