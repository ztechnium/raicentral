# Multi-Provider LLM Support

The RAI Control Plane supports **all major LLM providers** with a unified governance interface. 

## RaiCentral's own AI

Set one connection and every AI feature of RaiCentral uses it: the assistant, onboarding,
content rules, `/v1/execute` (with or without retrieval) and the judge.

```bash
RAI_AI_PROVIDER=openai   # openai | anthropic | gemini | vertex | openai_compatible
RAI_AI_MODEL=gpt-4o
RAI_AI_API_KEY=sk-...
```

DeepSeek, OpenRouter, vLLM, LiteLLM and Ollama work with `openai_compatible` and
`RAI_AI_BASE_URL` (for DeepSeek, `https://api.deepseek.com`). AI onboarding needs `https`.
Vertex uses `RAI_AI_LOCATION`, else `GCP_LOCATION`.

A prompt version can still choose in its `model_policy`:

| `model_policy` | What answers `/v1/execute` |
|----------------|----------------------------|
| no `provider` | `RAI_AI_*`, with `default_model` if the prompt names one |
| the same provider as `RAI_AI_PROVIDER` | `RAI_AI_*` connection and key |
| another provider and a `default_model` | that provider, with its own key below |
| `auto` | `RAI_AI_*`, then every provider that has a key |

Only `fallback_providers` adds more providers. OpenAI is no longer tried on its own when the
chosen provider fails. Without `RAI_AI_*` and without a provider in the prompt,
`/v1/execute` answers `503 AI_NOT_CONFIGURED`.

### Settings this replaces

| Old setting | What to do |
|-------------|------------|
| `CONTENT_EVALUATOR_PROVIDER`, `_MODEL`, `_API_KEY`, `_BASE_URL`, `_LOCATION`, `_GCP_PROJECT_ID`, `_SERVICE_ACCOUNT_JSON` | Move them to `RAI_AI_*`. Production does not start with `CONTENT_EVALUATOR_PROVIDER` and no `RAI_AI_PROVIDER`. |
| `ONBOARDING_AI_TARGETS_JSON`, `ONBOARDING_AI_KEY_*` | Move the target you use to `RAI_AI_*` (`openai_compatible`). |
| `LLM_PROVIDER`, `LLM_PROVIDER_MODEL` | Move them to `RAI_AI_PROVIDER` and `RAI_AI_MODEL`, and set `RAI_AI_API_KEY`. |
| A content evaluator saved for one AI system with its own key | Set `RAI_AI_*`. Until then its checks fail and are recorded; if it was fail-closed, calls are refused. |

The server logs `retired_setting_ignored` at startup for each old setting it still finds.

The rest of this page is about the keys for your agents' traffic, which a prompt version can
also name.

## Supported Providers

| Provider | Status | Best For | Configuration |
|----------|--------|----------|---------------|
| **OpenAI** | ✅ Production | General purpose, GPT-4 | `LLM_PROVIDER_API_KEY` |
| **Azure OpenAI** | ✅ Production | Enterprise, compliance | `AZURE_OPENAI_*` vars |
| **Anthropic (Claude)** | ✅ Production | Long context, safety | `ANTHROPIC_API_KEY` |
| **AWS Bedrock** | ✅ Production | AWS-native, regulatory | IAM credentials |
| **Google Vertex AI** | ✅ Production | GCP-native, PaLM models | Service account |
| **Ollama** | ✅ Production | On-prem, air-gapped | Local endpoint |

---

## Configuration

### 1. OpenAI

**Environment Variables**:
```bash
LLM_PROVIDER_API_KEY=sk-proj-...
LLM_PROVIDER_URL=https://api.openai.com/v1
```

**Model Policy** (in prompt version):
```json
{
  "provider": "openai",
  "default_model": "gpt-4o",
  "fallback_models": ["gpt-4-turbo", "gpt-3.5-turbo"]
}
```

**Cost**: Varies by model (GPT-4: $0.01/1K tokens, GPT-3.5: $0.0005/1K)

---

### 2. Azure OpenAI

**Environment Variables**:
```bash
AZURE_OPENAI_API_KEY=your-azure-key
AZURE_OPENAI_ENDPOINT=https://your-resource.openai.azure.com
AZURE_OPENAI_DEPLOYMENT=gpt-4-deployment
AZURE_OPENAI_API_VERSION=2024-02-15-preview
```

**Model Policy**:
```json
{
  "provider": "azure_openai",
  "default_model": "gpt-4-deployment"
}
```

**Why Azure OpenAI?**
- ✅ Enterprise SLAs (99.9% uptime)
- ✅ Regional data residency (EU, US, Asia)
- ✅ Private endpoints (VNet integration)
- ✅ Compliance certifications (SOC 2, ISO 27001, HIPAA)

---

### 3. Anthropic (Claude)

**Environment Variables**:
```bash
ANTHROPIC_API_KEY=sk-ant-...
```

**Model Policy**:
```json
{
  "provider": "anthropic",
  "default_model": "claude-3-5-sonnet-20241022"
}
```

**Available Models**:
- `claude-3-5-sonnet-20241022` - Best balance (200K context)
- `claude-3-opus-20240229` - Highest capability (200K context)
- `claude-3-haiku-20240307` - Fastest, cheapest (200K context)

**Strengths**:
- ✅ Constitutional AI (built-in safety)
- ✅ 200K token context window
- ✅ Strong refusal behavior for harmful content

---

### 4. AWS Bedrock

**Environment Variables**:
```bash
AWS_REGION=us-east-1
# Credentials come from the standard AWS chain: AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY,
# a shared config file, IRSA (web identity), an ECS task role or an EC2 instance role.
```

**Model Policy**:
```json
{
  "provider": "bedrock",
  "default_model": "anthropic.claude-3-sonnet-20240229-v1:0"
}
```

**Available Models**:
- `anthropic.claude-3-opus-*` - Claude 3 Opus
- `anthropic.claude-3-sonnet-*` - Claude 3 Sonnet
- `amazon.titan-text-express-v1` - Amazon Titan
- `mistral.mistral-large-*` - Mistral Large
- `meta.llama3-70b-*` - Llama 3 70B

**Setup**: no extra package. The identity needs `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream`. `/v1/execute` uses the Converse API, so any chat model that supports Converse works. Agents call Bedrock through the AI Gateway: see [Amazon Bedrock](developer/UNIFIED_AI_GATEWAY.md#amazon-bedrock).

Checked against the AWS signing specification and simulated responses, not against a live AWS account. Try one call in your account before you depend on it.

**Why Bedrock?**
- ✅ AWS-native integration (VPC, IAM, CloudWatch)
- ✅ No data leaves AWS infrastructure
- ✅ Multiple model providers in one API
- ✅ Pay-per-use pricing

---

### 5. Google Vertex AI

**Environment Variables**:
```bash
GCP_PROJECT_ID=your-project-id
GCP_LOCATION=us-central1
# Service account credentials via GOOGLE_APPLICATION_CREDENTIALS
```

**Model Policy**:
```json
{
  "provider": "vertex",
  "default_model": "gemini-1.5-pro-001"
}
```

**Available Models**:
- `gemini-1.5-pro-001` - Best for complex tasks
- `gemini-1.5-flash-001` - Fast, cost-effective
- `text-bison@002` - PaLM 2 for text

**Setup**: Requires `google-cloud-aiplatform`:
```bash
pip install google-cloud-aiplatform
```

**Why Vertex AI?**
- ✅ GCP-native (BigQuery, Cloud Storage integration)
- ✅ Gemini models with multimodal capabilities
- ✅ Enterprise support and SLAs  
- ✅ Data residency controls

---

### 6. Ollama (Local/On-Prem)

**Environment Variables**:
```bash
OLLAMA_ENDPOINT=http://localhost:11434
```

**Model Policy**:
```json
{
  "provider": "ollama",
  "default_model": "llama3"
}
```

**Setup Ollama**:
```bash
# Install Ollama
curl -fsSL https://ollama.com/install.sh | sh

# Pull models
ollama pull llama3        # Meta Llama 3 8B
ollama pull mistral       # Mistral 7B
ollama pull codellama     # Code Llama
ollama pull phi           # Microsoft Phi-2
```

**Available Models**: Any Ollama model (70+ options)

**Why Ollama?**
- ✅ **Zero API costs**
- ✅ Air-gapped / on-premises deployment
- ✅ Data never leaves your infrastructure
- ✅ Low latency (local GPU)
- ✅ HIPAA/GDPR compliant by design

---

## Per-Prompt Provider Selection

Each prompt version can specify its own provider:

```python
# Create prompt using Anthropic Claude
prompt_version = PromptVersion(
    prompt_id="sensitive_data_handler",
    version=1,
    template="Process this PII: {user_data}",
    model_policy={
        "provider": "anthropic",  # Use Claude for safety
        "default_model": "claude-3-5-sonnet-20241022",
        "fallback_models": ["claude-3-haiku-20240307"],
    },
)

# Create prompt using local Ollama
prompt_version = PromptVersion(
    prompt_id="internal_tool",
    version=1,
    template="Analyze log: {log_entry}",
    model_policy={
        "provider": "ollama",  # On-prem for sensitive logs
        "default_model": "llama3",
    },
)
```

---

## Provider Selection Strategy

| Use Case | Recommended Provider | Reason |
|----------|---------------------|---------|
| **General production** | Azure OpenAI | Enterprise SLA, compliance |
| **High safety requirements** | Anthropic Claude | Constitutional AI |
| **AWS-native stack** | AWS Bedrock | VPC integration, no data egress |
| **GCP-native stack** | Google Vertex AI | Multimodal, BigQuery integration |
| **Sensitive/regulated data** | Ollama | On-prem, zero external calls |
| **Cost optimization** | Ollama → Claude Haiku → GPT-3.5 | Tiered fallback |
| **Long context (>100K)** | Claude 3.5 Sonnet | 200K token window |

---

## Testing All Providers

```bash
# Test OpenAI
curl -X POST http://localhost:8001/v1/execute \
  -H "X-API-Key: YOUR_KEY" \
  -d '{"prompt_id": "openai_test", "prompt_version": 1, ...}'

# Test Anthropic
curl -X POST http://localhost:8001/v1/execute \
  -H "X-API-Key: YOUR_KEY" \
  -d '{"prompt_id": "claude_test", "prompt_version": 1, ...}'

# Test Ollama (local)
curl -X POST http://localhost:8001/v1/execute \
  -H "X-API-Key: YOUR_KEY" \
  -d '{"prompt_id": "ollama_test", "prompt_version": 1, ...}'
```

---

## Why We Used OpenAI for Testing

1. **You provided an OpenAI API key** - simplest to validate initially
2. **Most common** - 80%+ of enterprises use OpenAI
3. **Fast integration** - well-documented, simple auth

**But the architecture is provider-agnostic!** Switch providers by changing the `model_policy.provider` field.

---

## Provider Fallback Example

Tier your providers for resilience:

```json
{
  "provider": "azure_openai",
  "default_model": "gpt-4-deployment",
  "fallback_providers": [
    {"provider": "openai", "model": "gpt-4o"},
    {"provider": "anthropic", "model": "claude-3-5-sonnet-20241022"},
    {"provider": "ollama", "model": "llama3"}
  ]
}
```

If a provider fails, the next one is tried.

---

## Cost Comparison

| Provider | Input ($/1M tokens) | Output ($/1M tokens) | Context Window |
|----------|---------------------|----------------------|----------------|
| **GPT-4o** | $5.00 | $15.00 | 128K |
| **GPT-3.5 Turbo** | $0.50 | $1.50 | 16K |
| **Claude 3.5 Sonnet** | $3.00 | $15.00 | 200K |
| **Claude 3 Haiku** | $0.25 | $1.25 | 200K |
| **Bedrock Claude** | $3.00 | $15.00 | 200K |
| **Vertex Gemini Pro** | $3.50 | $10.50 | 1M |
| **Ollama (local)** | **$0.00** | **$0.00** | Varies |

*Prices as of Q1 2026, subject to change*

---

## Next Steps

1. **Configure your preferred provider** in `.env`
2. **Update seed script** to use your provider
3. **Test execution** with real LLM calls
4. **Deploy** with confidence knowing all prompts are governed

All providers go through the **same RAI pipeline**:
- ✅ Allowlist enforcement
- ✅ Input/output RAI guards
- ✅ Metadata-only audit logging
- ✅ Trace propagation
- ✅ Explainability

**The RAI Control Plane is truly provider-agnostic.**
