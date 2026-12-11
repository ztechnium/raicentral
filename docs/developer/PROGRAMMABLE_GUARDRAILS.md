# Programmable guardrails (RAI-WP23)

RaiCentral Community Edition ships **local-first programmable guardrails** for INPUT, OUTPUT, TOOL, and RAG surfaces. Core governance does not require a premium license.

## Surfaces

| Surface | Typical use |
|---|---|
| `INPUT` | User/prompt text before model or dispatch |
| `OUTPUT` | Model/agent response before release |
| `TOOL` | Tool / MCP arguments (JSON Schema + secrets + injection in strings) |
| `RAG` | Response checked for grounding against provided context |

## Built-in local validators

| Category | Behavior |
|---|---|
| `PII` | Email, phone, SSN, credit-card heuristics → DENY |
| `INJECTION` | Prompt-injection heuristics → DENY |
| `JAILBREAK` | DAN / developer-mode / bypass-safety heuristics → DENY |
| `SECRETS` | AWS keys, PEM private keys, JWT-like, API key assignments, bearer tokens → DENY |
| `JSON_SCHEMA` | WP15 JSON Schema subset validation on structured payloads → DENY on violation |
| `GROUNDING` | Significant claim tokens must overlap RAG context; empty required context fails closed |

Decision precedence: **DENY > FLAG > ALLOW**. Provider exceptions fail closed (DENY).

## Providers

- **`local`** — deterministic built-in validators (default)
- **Custom** — register trusted in-process callables or objects with `evaluate(request)`; remote URL / `exec` loading is not supported

```python
from rai_gateway.guardrails import (
    GuardrailDecision,
    GuardrailRequest,
    GuardrailResult,
    GuardrailService,
    register_guardrail_provider,
)

def block_acme(request: GuardrailRequest) -> GuardrailResult:
    text = str(request.content or "")
    if "acme-forbidden" in text.lower():
        return GuardrailResult(
            decision=GuardrailDecision.DENY.value,
            reason_codes=["custom_acme"],
            surface=request.surface,
        )
    return GuardrailResult(
        decision=GuardrailDecision.ALLOW.value,
        surface=request.surface,
        reason_codes=["custom_ok"],
    )

register_guardrail_provider("acme", block_acme)
result = GuardrailService().evaluate(
    GuardrailRequest(surface="INPUT", content="hello", providers=["local", "acme"])
)
```

## Message interception (WP09)

Use `GuardrailMessagePolicyEvaluator` as the `MessageInterceptionService` evaluator to run programmable guardrails on INPUT/OUTPUT gates. Destination allowlists from `MessagePolicyRules` still apply first. `FLAG` maps to `REQUIRE_APPROVAL` when `flag_as_approval=True` (default).

## HTTP API

- `GET /v1/guardrails/providers` — list registered providers
- `POST /v1/guardrails/evaluate` — evaluate a payload

Example:

```json
{
  "surface": "TOOL",
  "content": {"query": "list tickets"},
  "json_schema": {
    "type": "object",
    "required": ["query"],
    "properties": {"query": {"type": "string"}},
    "additionalProperties": false
  }
}
```

## Coexistence with Content Rules

- **Content Rules** (`risk_intelligence` / content gate) evaluate semantic policy-library rules, often via LLM/mock evaluators.
- **Guardrails** (this package) are programmable local/custom validators for PII, injection, jailbreak, secrets, schema, and grounding.

Both may run on a path; neither replaces runtime enforcement authorization.

## Security notes

- Fail closed on unknown providers (when `fail_closed=True`) and provider exceptions
- API finding payloads expose evidence span **length**, not raw secret/PII text
- No premium entitlement checks on the Core path
- Tests use inert fixtures only (no exploit development)
