"""Bedrock: SigV4 signing, model in the path, usage and text from every body shape."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import httpx
import pytest

from provider_gateway.fakes import Upstream
from rai_gateway.core.config import settings
from rai_gateway.provider_gateway.adapters.bedrock import (
    BedrockAdapter,
    BedrockStreamCollector,
)
from rai_gateway.provider_gateway.auth import (
    ProviderCredentialUnavailable,
    SettingsCredentialResolver,
)
from rai_gateway.provider_gateway.credentials import aws
from rai_gateway.provider_gateway.credentials.materialize import (
    materialize_upstream_credential,
)
from rai_gateway.provider_gateway.credentials.secret_resolver import (
    ResolvedProviderSecret,
)
from rai_gateway.provider_gateway.domain import ProxyRequest
from rai_gateway.provider_gateway.errors import ProviderGatewayError
from rai_gateway.provider_gateway.proxy import AdapterRegistry, ProviderProxy
from rai_gateway.provider_gateway.routing.apply import apply_candidate
from rai_gateway.provider_gateway.transport import UpstreamTransport

MODEL = "anthropic.claude-3-haiku-20240307-v1:0"
SECRET = "test-secret-key"


@pytest.fixture(autouse=True)
def _aws(monkeypatch, tmp_path):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDTEST")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", SECRET)
    monkeypatch.setenv("AWS_SESSION_TOKEN", "session-token")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    monkeypatch.setattr(settings, "aws_region", "eu-west-1")
    monkeypatch.setattr(settings, "bedrock_runtime_url", None)
    aws.aws_credential_provider.reset()
    yield
    aws.aws_credential_provider.reset()


def _request(operation="converse", model=MODEL, body=None, **headers) -> ProxyRequest:
    return ProxyRequest(
        method="POST",
        path=f"/providers/bedrock/model/{model}/{operation}",
        headers={"content-type": "application/json", **headers},
        body=json.dumps(body or {}).encode(),
    )


def _expected_signature(request: httpx.Request) -> str:
    """SigV4 written out from the AWS specification, not from botocore."""
    scope, signed, _ = [
        part.split("=", 1)[1]
        for part in request.headers["authorization"].split(" ", 1)[1].split(", ")
    ]
    _, date, region, service, terminator = scope.split("/")
    names = signed.split(";")
    canonical = "\n".join(
        [
            request.method,
            quote(urlsplit(str(request.url)).path, safe="/~"),
            "",
            *[f"{n}:{request.headers[n].strip()}" for n in names],
            "",
            signed,
            hashlib.sha256(request.content).hexdigest(),
        ]
    )
    to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            request.headers["x-amz-date"],
            f"{date}/{region}/{service}/{terminator}",
            hashlib.sha256(canonical.encode()).hexdigest(),
        ]
    )
    key = f"AWS4{SECRET}".encode()
    for part in (date, region, service, terminator):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()


def _forwarded(request: ProxyRequest) -> httpx.Request:
    adapter = BedrockAdapter()
    credential = SettingsCredentialResolver().resolve("bedrock")
    return httpx.Request(
        request.method,
        adapter.upstream_url(request, credential),
        headers=adapter.upstream_headers(request, credential),
        content=request.body,
    )


@pytest.mark.parametrize(
    "model",
    [
        MODEL,
        "arn:aws:bedrock:eu-west-1:123456789012:inference-profile/eu.amazon.nova-pro-v1:0",
    ],
)
def test_request_is_signed_for_the_url_that_is_sent(model) -> None:
    sent = _forwarded(
        _request(
            model=model,
            body={"messages": []},
            authorization="Bearer rai_runtime_secret",
            **{"x-rai-agent-key": "rai_runtime_secret", "x-amz-date": "19700101"},
        )
    )
    authorization = sent.headers["authorization"]
    assert sent.url.host == "bedrock-runtime.eu-west-1.amazonaws.com"
    assert sent.url.raw_path.decode() == f"/model/{quote(model, safe='')}/converse"
    assert "/eu-west-1/bedrock/aws4_request" in authorization
    assert authorization.endswith(f"Signature={_expected_signature(sent)}")
    assert sent.headers["x-amz-security-token"] == "session-token"
    assert "rai_runtime_secret" not in str(sent.headers.raw)
    assert SECRET not in repr(SettingsCredentialResolver().resolve("bedrock").signer)


def test_no_aws_credentials_fails_closed(monkeypatch) -> None:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name)
    with pytest.raises(ProviderCredentialUnavailable):
        SettingsCredentialResolver().resolve("bedrock")


@pytest.mark.parametrize(
    "path",
    [
        "/providers/bedrock/async-invoke",
        "/providers/bedrock/guardrail/x/version/1/apply",
        "/providers/bedrock/model/converse",
        "/providers/bedrock/model/a/../b/converse",
        "/providers/bedrock/model/a?b/converse",
        "/providers/bedrock/model/a%3Fb/converse",
    ],
)
def test_other_operations_are_refused(path) -> None:
    with pytest.raises(ProviderGatewayError) as exc:
        BedrockAdapter().extract_governance_action(
            ProxyRequest(method="POST", path=path, headers={}, body=b"{}")
        )
    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    "body,tokens,text",
    [
        (
            {
                "output": {"message": {"content": [{"text": "hi"}]}},
                "usage": {"inputTokens": 3, "outputTokens": 4, "totalTokens": 7},
            },
            (3, 4, 7),
            "hi",
        ),
        (
            {
                "content": [{"type": "text", "text": "hi"}],
                "usage": {"input_tokens": 3, "output_tokens": 4},
            },
            (3, 4, 7),
            "hi",
        ),
        (
            {
                "inputTextTokenCount": 3,
                "results": [{"tokenCount": 4, "outputText": "hi"}],
            },
            (3, 4, 7),
            "hi",
        ),
        (
            {
                "generation": "hi",
                "prompt_token_count": 3,
                "generation_token_count": 4,
            },
            (3, 4, 7),
            "hi",
        ),
    ],
)
def test_usage_and_text_of_each_model_family(body, tokens, text) -> None:
    adapter = BedrockAdapter()
    usage = adapter.extract_usage(body)
    assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == tokens
    assert adapter.extract_response_text(body) == text


def test_prompt_text_covers_system_and_messages() -> None:
    body = {
        "system": [{"text": "be brief"}],
        "messages": [{"role": "user", "content": [{"text": "hello"}]}],
    }
    adapter = BedrockAdapter()
    assert adapter.extract_prompt_text(_request(body=body)) == "be brief\nhello"
    assert adapter.extract_prompt_text(_request(body={"inputText": "t"})) == "t"


def _frame(payload: dict) -> bytes:
    """One AWS event stream message without headers."""
    import struct
    from binascii import crc32

    data = json.dumps(payload).encode()
    prelude = struct.pack("!II", len(data) + 16, 0)
    head = prelude + struct.pack("!I", crc32(prelude))
    return head + data + struct.pack("!I", crc32(head + data))


def _wrapped(event: dict) -> dict:
    return {"bytes": base64.b64encode(json.dumps(event).encode()).decode()}


def test_stream_usage_and_text() -> None:
    converse = b"".join(
        _frame(e)
        for e in (
            {"delta": {"text": "hel"}, "contentBlockIndex": 0},
            {"delta": {"text": "lo"}, "contentBlockIndex": 0},
            {"usage": {"inputTokens": 5, "outputTokens": 2, "totalTokens": 7}},
        )
    )
    invoke = b"".join(
        _frame(_wrapped(e))
        for e in (
            {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
            {"type": "content_block_delta", "delta": {"text": "hello"}},
            {"type": "message_delta", "usage": {"output_tokens": 2}},
        )
    )
    for stream in (converse, invoke):
        collector = BedrockStreamCollector()
        for i in range(0, len(stream), 11):  # frames split across network chunks
            collector.feed(stream[i : i + 11])
        usage = collector.usage()
        assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (
            5,
            2,
            7,
        )
        assert collector.text() == "hello"


def test_only_streaming_operations_stream() -> None:
    adapter = BedrockAdapter()
    assert adapter.is_streaming(_request("converse-stream"))
    assert adapter.is_streaming(_request("invoke-with-response-stream"))
    assert not adapter.is_streaming(_request("invoke", body={"stream": True}))


def test_routing_changes_the_model_in_the_path() -> None:
    routed = apply_candidate(
        _request(body={"messages": []}),
        SimpleNamespace(provider="bedrock", model_name="amazon.nova-lite-v1:0"),
    )
    assert routed.path == "/providers/bedrock/model/amazon.nova-lite-v1:0/converse"
    assert json.loads(routed.body) == {"messages": []}


def _ref(provider, credential_type, **transport):
    return SimpleNamespace(
        id=None,
        provider=provider,
        credential_type=credential_type,
        credential_key="k",
        transport_config=transport,
        base_url_override=None,
    )


def _secret(value):
    return ResolvedProviderSecret({"value": value}, "ENVIRONMENT", "RAI_X")


def test_bedrock_api_key_goes_to_bedrock() -> None:
    cred = materialize_upstream_credential(
        _ref("bedrock", "API_KEY", region="us-west-2"), _secret("bedrock-key")
    )
    assert cred.base_url == "https://bedrock-runtime.us-west-2.amazonaws.com"
    assert cred.headers["Authorization"] == "Bearer bedrock-key"


def test_key_of_a_provider_without_a_known_host_is_not_sent_elsewhere() -> None:
    with pytest.raises(ValueError):
        materialize_upstream_credential(_ref("mistral", "API_KEY"), _secret("k"))


def test_role_connection_assumes_the_role(monkeypatch) -> None:
    from botocore.credentials import AssumeRoleCredentialFetcher

    seen = []

    def fetch(self):
        seen.append(self._role_arn)
        return {
            "access_key": "AKIDROLE",
            "secret_key": "s",
            "token": "t",
            "expiry_time": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(AssumeRoleCredentialFetcher, "fetch_credentials", fetch)
    arn = "arn:aws:iam::123456789012:role/bedrock-agent"
    ref = _ref("bedrock", "AWS_IAM_ROLE")
    for _ in range(2):
        cred = materialize_upstream_credential(ref, _secret(arn))
        assert cred.signer.credentials.access_key == "AKIDROLE"
    assert seen == [arn]


@pytest.mark.parametrize("value", ["", "not-an-arn", "arn:aws:iam::1:user/x"])
def test_bad_role_never_falls_back_to_the_gateway_credentials(value) -> None:
    with pytest.raises(ValueError):
        materialize_upstream_credential(_ref("bedrock", "AWS_IAM_ROLE"), _secret(value))


async def test_model_the_agent_may_not_use_never_reaches_aws(
    db_session, model_stack, monkeypatch
) -> None:
    monkeypatch.setattr(
        settings, "provider_gateway_outbound_allowlist", "amazonaws.com"
    )
    upstream = Upstream(lambda request: httpx.Response(200, json={}))
    proxy = ProviderProxy(
        AdapterRegistry([BedrockAdapter()]),
        mode="ENFORCE",
        credentials=SettingsCredentialResolver(),
        transport=UpstreamTransport(
            httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        ),
        session_scope=lambda: nullcontext(db_session),
    )
    # The body names a model the agent may use; the path names the one AWS would run.
    response = await proxy.handle(
        _request(
            body={"model": model_stack["model_name"]},
            **{"x-rai-agent-key": model_stack["secret"]},
        ),
        db=db_session,
    )
    assert response.status_code == 403
    assert upstream.requests == []
