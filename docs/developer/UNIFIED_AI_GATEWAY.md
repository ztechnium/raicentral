# Unified AI Gateway (RAI-WP17)

**Edition:** Community Core (Apache-2.0)  
**Repository:** `ztechnium/raicentral`  
**Depends on:** RAI-WP04 bypass prevention, RAI-WP08 open-core extension foundation

This page describes the **product-facing** OpenAI-compatible gateway. Internal build notes live under `docs/network-rai/`.

## What it is

RaiCentral exposes provider-compatible HTTP mounts so existing OpenAI (and other provider) SDKs can target the gateway instead of calling providers directly.

```text
Client SDK
  → /providers/{provider}/{api_version}/...
  → authenticate runtime identity
  → evaluate policy / authority / budgets
  → ALLOW | DENY | REQUIRE_APPROVAL
  → (ALLOW only) forward with server-side provider credentials
  → finalize decision receipt + cost attribution metadata
```

Community Edition does **not** require a premium license for this path. Premium extensions must not duplicate or bypass this enforcement.

## OpenAI-compatible base URL

Point the OpenAI SDK at RaiCentral and use a **runtime credential** (not an OpenAI API key):

```ts
const client = new OpenAI({
  apiKey: process.env.RAI_RUNTIME_CREDENTIAL,
  baseURL: "https://<host>/providers/openai/v1",
});
```

Initial OpenAI operations:

| Path | Operation |
|---|---|
| `POST .../chat/completions` | `chat.completions` |
| `POST .../responses` | `responses` |
| `POST .../embeddings` | `embeddings` |
| `GET .../models` | `models.list` |

Other providers mount under `/providers/<name>/...` (Anthropic, Azure OpenAI, Gemini, Vertex, Bedrock, Ollama). A unified Google GenAI rewrite also exists at `/providers/genai`.

### Amazon Bedrock

| Path | Operation |
|---|---|
| `POST /providers/bedrock/model/{modelId}/converse` | `converse` |
| `POST /providers/bedrock/model/{modelId}/converse-stream` | `converse`, streamed |
| `POST /providers/bedrock/model/{modelId}/invoke` | `invoke` |
| `POST /providers/bedrock/model/{modelId}/invoke-with-response-stream` | `invoke`, streamed |

Any other Bedrock path is refused with `404`. Policy decides on the model in the path, because that is the one AWS runs; a model named in the body is ignored. `{modelId}` can be a model ID or an inference profile ID or ARN.

The gateway signs each request (SigV4) with its own AWS credentials from the standard chain. With isolated credentials, a provider connection of type `AWS_IAM_ROLE` holds a role ARN that the gateway assumes, and `API_KEY` holds an Amazon Bedrock API key. If neither can be used, the call fails closed with `503`.

AWS SDKs work with the runtime credential as the Bedrock bearer token:

```python
import os, boto3

os.environ["AWS_BEARER_TOKEN_BEDROCK"] = os.environ["RAI_RUNTIME_CREDENTIAL"]
bedrock = boto3.client(
    "bedrock-runtime",
    region_name="us-east-1",
    endpoint_url="https://<host>/providers/bedrock",
)
```

## Governance behavior

| Decision | HTTP | Upstream call |
|---|---|---|
| ALLOW | provider-native success/error | yes |
| DENY | `403` with `rai.decision=DENY` | no |
| REQUIRE_APPROVAL | `409` with `APPROVAL_REQUIRED` | no |
| Missing/invalid runtime identity | `401` | no |
| No upstream provider credential | `503` fail-closed | no |

Successful and failed governed calls finalize a **receipt**. The response may include `x-rai-receipt-id`. Receipts store digests, usage, status, and FinOps metadata — **not** prompt or completion bodies.

## Content Rules

Content Rules read the prompt and the answer of a call. They apply when the AI system has a
content evaluator and enabled rules, by the agent version's mode: `ENFORCE` (default),
`OBSERVE` or `OFF`.

| Route | Prompt | Answer | Streamed answer |
| --- | --- | --- | --- |
| OpenAI: Chat Completions, Responses, Completions | yes | yes | recorded only |
| Anthropic: Messages, Message Batches | yes | Messages only | recorded only |
| Google AI, Vertex AI, Bedrock | yes | yes | recorded only |
| Azure OpenAI | yes | yes | recorded only |
| Ollama: OpenAI-compatible, `/api/chat`, `/api/generate` | yes | yes | recorded only |

- In `ENFORCE` a violation answers `403 CONTENT_POLICY_DENIED`. A refused prompt never
  reaches the provider.
- A streamed answer is already with the client when it can be judged. It is evaluated after
  the stream ends and recorded on the trajectory, not blocked.
- The rules see text, including tool results and text documents in the conversation. They do
  not see images, audio, encoded files, tool call arguments, or content the provider stores
  (`previous_response_id`, uploaded files).
- Not checked, because they generate no answer: embeddings, OpenAI `moderations` and
  Anthropic `messages/count_tokens`.
- Ollama's native `/api/chat` and `/api/generate` stream unless the request says
  `"stream": false`, so without it the answer is recorded, not blocked.

See [Gateway latency](../operations/GATEWAY_LATENCY.md) for what evaluation costs per call.

## Cost attribution

On allowed executions, `execution_report.finops` carries:

- estimated tokens/cost (catalog or heuristic)
- actual tokens from provider-reported usage when present
- variance and optional reservation id from policy context

Deeper FinOps product surfaces (budgets UI, reconciliation) continue under later work packages (e.g. RAI-WP25). WP17 requires that cost attribution metadata is attached on the governed gateway path.

Scoped **virtual keys** with RPM/TPM limits and revocation are documented in [VIRTUAL_KEYS_AND_RATE_LIMITS.md](./VIRTUAL_KEYS_AND_RATE_LIMITS.md) (RAI-WP20).

Customer-owned upstream credentials (BYOK) are documented in [PROVIDER_CONNECTIONS_BYOK.md](./PROVIDER_CONNECTIONS_BYOK.md). When `PROVIDER_GATEWAY_ISOLATED_CREDENTIALS=true`, the gateway injects the granted connection secret and fails closed if the grant or secret is missing.

**Exact and semantic response caching** (tenant-safe keys, TTL, policy revalidation) is documented in [GATEWAY_RESPONSE_CACHING.md](./GATEWAY_RESPONSE_CACHING.md) (RAI-WP21).

**Streaming and multimodal** (safe cancel, modality allowlist, usage settlement) is documented in [STREAMING_AND_MULTIMODAL.md](./STREAMING_AND_MULTIMODAL.md) (RAI-WP22).

## Open-core repository boundaries

| Repository | Role |
|---|---|
| `ztechnium/raicentral` | This gateway and all Core governance |
| `ztechnium/raicentral-enterprise` | Premium extensions only (versioned contracts) |
| `ztechnium/raicentral-cloud` | Hosted SaaS provisioning/billing/ops |

Tenant isolation architecture is Core. Hosted tenant lifecycle is SaaS (`raicentral-cloud`) and is not required to run this gateway self-hosted.

## Verification

```bash
uv run pytest tests/provider_gateway/test_unified_ai_gateway_wp17.py -q
```

Related tests: `tests/provider_gateway/test_openai_compatible_gateway.py`, `test_provider_proxy_core.py`, `test_gateway_finops.py`.
