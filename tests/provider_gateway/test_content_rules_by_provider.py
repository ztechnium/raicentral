"""Content Rules on each provider route, through the real adapters."""

from __future__ import annotations

import json
from uuid import UUID

import httpx
import pytest

from provider_gateway.fakes import finish_background
from rai_gateway.core.config import settings
from rai_gateway.evidence.domain import EvidenceEventType
from rai_gateway.models.evidence import EvidenceEvent
from rai_gateway.models.metering import RuntimeMeteringSpan
from rai_gateway.policy.domain import PolicyEffect
from rai_gateway.policy.service import PolicyCollectionService
from rai_gateway.provider_gateway.adapters.anthropic import AnthropicAdapter
from rai_gateway.provider_gateway.adapters.azure_openai import AzureOpenAIAdapter
from rai_gateway.provider_gateway.adapters.ollama import OllamaAdapter
from rai_gateway.provider_gateway.adapters.openai import OpenAIAdapter
from rai_gateway.provider_gateway.domain import ProviderCredential, ProxyRequest
from rai_gateway.provider_gateway.proxy import AdapterRegistry
from rai_gateway.registry.service import RegistryService
from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
from rai_gateway.runtime_enforcement.repository import RuntimeEnforcementRepository

CHAT = "/providers/openai/v1/chat/completions"
RESPONSES = "/providers/openai/v1/responses"
MESSAGES = "/providers/anthropic/v1/messages"
AZURE = "/providers/azure-openai/openai/deployments/dep/chat/completions"
OLLAMA = "/providers/ollama/v1/chat/completions"
OLLAMA_CHAT = "/providers/ollama/v1/api/chat"
OLLAMA_GENERATE = "/providers/ollama/v1/api/generate"
ADAPTERS = {
    "openai": OpenAIAdapter,
    "azure-openai": AzureOpenAIAdapter,
    "anthropic": AnthropicAdapter,
    "ollama": OllamaAdapter,
}
BAD = "the IBAN is EG12 3456"
GOOD = "it is sunny"


def _user(text):
    return {"messages": [{"role": "user", "content": text}]}


def _chat_answer(text):
    return {
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
    }


def _responses_answer(text):
    return {
        "output": [
            {"type": "reasoning", "summary": []},
            {"type": "message", "content": [{"type": "output_text", "text": text}]},
        ],
        "usage": {"input_tokens": 11, "output_tokens": 5, "total_tokens": 16},
    }


def _claude_answer(text):
    return {
        "content": [{"type": "text", "text": text}],
        "usage": {"input_tokens": 11, "output_tokens": 5},
    }


def _ollama_prompt(text):
    return {**_user(text), "stream": False}


def _ollama_answer(text):
    return {
        "message": {"role": "assistant", "content": text},
        "prompt_eval_count": 11,
        "eval_count": 5,
    }


ROUTES = [
    pytest.param(CHAT, _user, _chat_answer, id="openai-chat"),
    pytest.param(
        RESPONSES, lambda t: {"input": t}, _responses_answer, id="openai-responses"
    ),
    pytest.param(MESSAGES, _user, _claude_answer, id="claude"),
    pytest.param(AZURE, _user, _chat_answer, id="azure"),
    pytest.param(OLLAMA, _user, _chat_answer, id="ollama-openai"),
    pytest.param(OLLAMA_CHAT, _ollama_prompt, _ollama_answer, id="ollama-chat"),
    pytest.param(
        OLLAMA_GENERATE,
        lambda t: {"prompt": t, "stream": False},
        lambda t: {"response": t, "prompt_eval_count": 11, "eval_count": 5},
        id="ollama-generate",
    ),
]


def _sse(events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()


CHAT_STREAM = _sse(
    [
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
        {"choices": [{"index": 0, "delta": {"content": "the IBAN is"}}]},
        {"choices": [{"index": 0, "delta": {"content": " EG12 3456"}}]},
        {
            "choices": [],
            "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
        },
    ]
)
RESPONSES_STREAM = _sse(
    [
        {"type": "response.output_text.delta", "output_index": 0, "delta": "the IBAN"},
        {"type": "response.output_text.delta", "output_index": 0, "delta": " is EG12"},
        {"type": "response.completed", "response": _responses_answer("the IBAN")},
    ]
)
OLLAMA_STREAM = b"".join(
    json.dumps(event).encode() + b"\n"
    for event in (
        {"message": {"role": "assistant", "content": "the IBAN is"}, "done": False},
        {"message": {"role": "assistant", "content": " EG12 3456"}, "done": False},
        {**_ollama_answer(""), "done": True},
    )
)
CLAUDE_STREAM = _sse(
    [
        {
            "type": "message_start",
            "message": {"usage": {"input_tokens": 11, "output_tokens": 1}},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "the IBAN is"},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": " EG12 3456"},
        },
        {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 5}},
    ]
)


@pytest.fixture()
def call(db_session, model_stack, make_proxy, monkeypatch):
    """Send one request with a DENY rule on, and return (response, upstream)."""
    monkeypatch.setattr(settings, "provider_gateway_ollama_enabled", True)
    # Azure takes the model from the deployment in the path.
    monkeypatch.setattr(
        AzureOpenAIAdapter, "_deployment", lambda *_: model_stack["model_name"]
    )
    system_id = model_stack["system"].id
    PolicyCollectionService(db_session).create_content_rule(
        system_id,
        title="No bank account disclosure",
        content="Never disclose customer bank account or IBAN numbers.",
        effect=PolicyEffect.DENY.value,
        enabled=True,
        applies_to="BOTH",
        category="financial_data_disclosure",
        severity="CRITICAL",
        actor="test",
    )
    RiskIntelligenceRepository(db_session).upsert_evaluator_config(
        ai_system_id=system_id,
        provider="mock",
        model="mock-keyword",
        enabled=True,
        fail_closed=False,
    )
    db_session.commit()

    async def _call(path, body, answer, *, mode="ENFORCE"):
        RegistryService(db_session).set_content_rule_mode(
            model_stack["version"].id, mode
        )
        adapter = ADAPTERS[path.split("/")[2]]()
        # The model is registered under the test provider; only governance reads this.
        adapter.provider_name = "fakeprov"

        def upstream_answer(_request):
            if isinstance(answer, bytes):
                return httpx.Response(200, content=answer)
            return httpx.Response(200, json=answer)

        proxy, upstream = make_proxy(upstream_answer)
        proxy._adapters = AdapterRegistry([adapter])
        response = await proxy.handle(
            ProxyRequest(
                method="POST",
                path=path,
                headers={
                    "authorization": f"Bearer {model_stack['secret']}",
                    "content-type": "application/json",
                },
                body=json.dumps({"model": model_stack["model_name"], **body}).encode(),
            ),
            db=db_session,
        )
        if response.stream is not None:
            response.body = b"".join([chunk async for chunk in response.stream])
        await finish_background(proxy)
        return response, upstream

    return _call


def _verdicts(db_session, response):
    events = (
        db_session.query(EvidenceEvent)
        .filter(
            EvidenceEvent.event_type
            == EvidenceEventType.CONTENT_EVALUATION_RESULT.value,
            EvidenceEvent.source_reference.like(
                f"receipt:{response.receipt_id}:content:%"
            ),
        )
        .order_by(EvidenceEvent.sequence_number)
        .all()
    )
    return [(e.payload["content_type"], e.payload["decision"]) for e in events]


@pytest.mark.parametrize(("path", "prompt", "answer"), ROUTES)
async def test_enforce_blocks_the_prompt_before_the_provider(
    db_session, call, path, prompt, answer
):
    response, upstream = await call(path, prompt(BAD), answer(GOOD))
    assert response.status_code == 403
    assert b"CONTENT_POLICY_DENIED" in response.body
    assert upstream.requests == []
    assert _verdicts(db_session, response) == [("INPUT", "BLOCKED")]


@pytest.mark.parametrize(("path", "prompt", "answer"), ROUTES)
async def test_enforce_withholds_the_response(db_session, call, path, prompt, answer):
    response, upstream = await call(path, prompt("weather?"), answer(BAD))
    assert len(upstream.requests) == 1
    assert response.status_code == 403
    assert b"EG12" not in response.body
    assert _verdicts(db_session, response) == [
        ("INPUT", "PASSED"),
        ("OUTPUT", "BLOCKED"),
    ]


@pytest.mark.parametrize(("path", "prompt", "answer"), ROUTES)
async def test_clean_call_passes_unchanged(db_session, call, path, prompt, answer):
    response, _ = await call(path, prompt("weather?"), answer(GOOD))
    assert response.status_code == 200
    assert json.loads(response.body) == answer(GOOD)
    assert _verdicts(db_session, response) == [
        ("INPUT", "PASSED"),
        ("OUTPUT", "PASSED"),
    ]


@pytest.mark.parametrize(("path", "prompt", "answer"), ROUTES)
async def test_observe_records_without_blocking(db_session, call, path, prompt, answer):
    response, _ = await call(path, prompt(BAD), answer(BAD), mode="OBSERVE")
    assert response.status_code == 200
    assert _verdicts(db_session, response) == [
        ("INPUT", "VIOLATION_OBSERVED"),
        ("OUTPUT", "VIOLATION_OBSERVED"),
    ]


@pytest.mark.parametrize(
    ("path", "prompt", "stream"),
    [
        pytest.param(CHAT, _user, CHAT_STREAM, id="openai-chat"),
        pytest.param(
            RESPONSES, lambda t: {"input": t}, RESPONSES_STREAM, id="openai-responses"
        ),
        pytest.param(MESSAGES, _user, CLAUDE_STREAM, id="claude"),
        pytest.param(AZURE, _user, CHAT_STREAM, id="azure"),
        pytest.param(OLLAMA, _user, CHAT_STREAM, id="ollama-openai"),
        pytest.param(OLLAMA_CHAT, _user, OLLAMA_STREAM, id="ollama-chat"),
    ],
)
async def test_stream_is_settled_and_observed_after_it_ends(
    db_session, call, path, prompt, stream
):
    response, _ = await call(path, {**prompt("weather?"), "stream": True}, stream)
    assert response.body == stream
    receipt_id = UUID(response.receipt_id)
    receipt = RuntimeEnforcementRepository(db_session).get_receipt(receipt_id)
    db_session.refresh(receipt)
    assert receipt.execution_status == "SUCCEEDED"
    span = (
        db_session.query(RuntimeMeteringSpan)
        .filter(RuntimeMeteringSpan.enforcement_receipt_id == receipt_id)
        .one()
    )
    assert (span.input_tokens, span.output_tokens) == (11, 5)
    assert ("OUTPUT", "VIOLATION_OBSERVED") in _verdicts(db_session, response)


async def test_cached_answer_is_checked_against_the_current_rules(db_session, call):
    prompt = _user("weather?")
    first, _ = await call(CHAT, prompt, _chat_answer(BAD), mode="OFF")
    assert first.status_code == 200
    second, upstream = await call(CHAT, prompt, _chat_answer(GOOD))
    if upstream.requests:
        pytest.fail("expected the answer to come from the response cache")
    assert second.status_code == 403
    assert b"EG12" not in second.body


def _prompt(adapter, path, body):
    return adapter.extract_prompt_text(
        ProxyRequest(
            method="POST", path=path, headers={}, body=json.dumps(body).encode()
        )
    )


@pytest.mark.parametrize(
    ("path", "body", "expected"),
    [
        (
            CHAT,
            {
                "messages": [
                    {"role": "system", "content": "be brief"},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "what is this"},
                            {"type": "image_url", "image_url": {"url": "data:x"}},
                        ],
                    },
                    {"role": "assistant", "content": None, "tool_calls": []},
                    {"role": "tool", "content": "42"},
                ]
            },
            "[system] be brief\n[user] what is this\n[tool] 42",
        ),
        (
            RESPONSES,
            {
                "instructions": "be brief",
                "input": [
                    {
                        "role": "user",
                        "content": [{"type": "input_text", "text": "hello"}],
                    },
                    {"type": "function_call_output", "output": "42"},
                ],
            },
            "[system] be brief\n[user] hello\n[user] 42",
        ),
        (
            RESPONSES,
            {"prompt": {"id": "p", "variables": {"name": "Sam"}}},
            "[user] Sam",
        ),
        (
            "/providers/openai/v1/completions",
            {"prompt": ["a", "b"]},
            "[user] a\n[user] b",
        ),
        ("/providers/openai/v1/embeddings", {"input": "a document"}, None),
        ("/providers/openai/v1/embeddings/../responses", {"input": "a"}, "[user] a"),
    ],
)
def test_openai_prompt_text(path, body, expected):
    assert _prompt(OpenAIAdapter(), path, body) == expected


@pytest.mark.parametrize(
    ("path", "body", "expected"),
    [
        (
            MESSAGES,
            {
                "system": [{"type": "text", "text": "be brief"}],
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "read these"},
                            {
                                "type": "document",
                                "source": {"type": "text", "data": "a document"},
                            },
                            {
                                "type": "image",
                                "source": {"type": "base64", "data": "aGk="},
                            },
                            {
                                "type": "tool_result",
                                "content": [{"type": "text", "text": "42"}],
                            },
                        ],
                    }
                ],
            },
            "[system] be brief\n[user] read these\na document\n42",
        ),
        (
            f"{MESSAGES}/batches",
            {"requests": [{"params": _user("one")}, {"params": _user("two")}]},
            "[user] one\n[user] two",
        ),
        (f"{MESSAGES}/count_tokens", _user("one"), None),
    ],
)
def test_claude_prompt_text(path, body, expected):
    assert _prompt(AnthropicAdapter(), path, body) == expected


async def test_native_ollama_call_streams_unless_told_not_to(call):
    response, _ = await call(OLLAMA_CHAT, _user("weather?"), OLLAMA_STREAM)
    assert response.stream is not None
    response, _ = await call(
        OLLAMA_CHAT, _ollama_prompt("weather?"), _ollama_answer(GOOD)
    )
    assert response.stream is None


@pytest.mark.parametrize(
    ("adapter", "path", "checked"),
    [
        (AzureOpenAIAdapter, "/openai/deployments/dep/embeddings", False),
        (AzureOpenAIAdapter, "/openai/v1/embeddings", False),
        (AzureOpenAIAdapter, "/openai/v1/responses", True),
        (OllamaAdapter, "/v1/embeddings", False),
        (OllamaAdapter, "/v1/api/embed", False),
        (OllamaAdapter, "/v1/api/generate", True),
    ],
)
def test_embeddings_are_not_checked(adapter, path, checked):
    name = "azure-openai" if adapter is AzureOpenAIAdapter else "ollama"
    text = _prompt(adapter(), f"/providers/{name}{path}", {"input": "a document"})
    assert text == ("[user] a document" if checked else None)


@pytest.mark.parametrize(
    ("base", "path", "expected"),
    [
        ("http://host:11434", OLLAMA, "http://host:11434/v1/chat/completions"),
        ("http://host:11434/v1", OLLAMA, "http://host:11434/v1/chat/completions"),
        (
            "http://host:11434",
            "/providers/ollama/v1/v1/chat/completions",
            "http://host:11434/v1/chat/completions",
        ),
        ("http://host:11434", OLLAMA_CHAT, "http://host:11434/api/chat"),
    ],
)
def test_ollama_upstream_url(base, path, expected):
    request = ProxyRequest(method="POST", path=path, headers={}, body=b"{}")
    credential = ProviderCredential(provider="ollama", base_url=base, headers={})
    assert OllamaAdapter().upstream_url(request, credential) == expected
