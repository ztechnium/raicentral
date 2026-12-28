# Programmable guardrails (RAI-WP23)

RaiCentral Community Edition ships **local-first programmable guardrails** for INPUT, OUTPUT, TOOL, and RAG surfaces. Core governance does not require a premium license.

There are two layers:

1. **Guardrail templates**: ready-made checks that you switch on in the console. They run on live traffic.
2. **Programmable validators**: the `evaluate` API and custom providers for your own code (from "Surfaces" on).

## Guardrail templates

Open **Risk → Guardrails**. Every template is **off** until someone with `policies:write` turns it on, for the whole organization or for one AI system. A setting saved for an AI system replaces the organization setting for that system.

| Category | Templates |
|---|---|
| Privacy | PII, Egypt (national ID, mobile, IBAN), Saudi Arabia and UAE, GDPR, GDPR special categories, HIPAA PHI, PCI DSS |
| Security | Prompt injection, indirect prompt injection, jailbreak, system prompt leakage, secrets, hidden text, data exfiltration links, unsafe output |
| Agents and tools | Injection in tool arguments, destructive actions, internal network access (SSRF), size and repetition limits |
| Content safety | Insults, hate speech, violence and weapons, self-harm, sexual content, illegal activity |
| Business and trust | Denied topics, competitor mentions, professional advice, bias and stereotypes, claims to be human |

### Settings

- **Mode**: `OFF`, `OBSERVE` (record only) or `ENFORCE` (record and act).
- **Action**: `MASK` replaces the match, `BLOCK` refuses the call. Only templates that match exact values can mask.
- **Applies to**: `INPUT`, `OUTPUT`, `TOOL_CALL`, `TOOL_RESULT`.
- **Detects**: each detector in a template can be switched off on its own.
- **Always allow**, **terms**, **mask style** and **size limit**, where they apply. Terms are plain text, never regular expressions.

### Where they run

| Path | What happens |
|---|---|
| AI Gateway request | Checked before the provider sees it. Masked text is also what Content Rules, the cache and evidence see. Refused with `403 GUARDRAIL_DENIED`. |
| AI Gateway reply | Checked before it is returned, cached replies included. |
| Streamed reply | Already delivered, so it is **recorded only**, never masked or blocked. |
| Tool calls (SDK, client hooks, MCP gateway) | Checked after policy and before risk and approval. The arguments cannot be rewritten, so `MASK` blocks. |
| Tool results (data access authorization, MCP adapter) | Masked or withheld before the agent reads them. |
| Message interception | Organization settings only. `MASK` blocks. |

If guardrails cannot be evaluated, the call is refused (`GUARDRAIL_UNAVAILABLE`). Evidence stores the template, the detector and a count, never the matched text.

### Limits

- Detection is local and deterministic: patterns, checksums and phrase lists, with no model call. Templates marked `HEURISTIC` miss rewording and can flag harmless text. Start them in `OBSERVE`, and use Content Rules for meaning-based checks.
- Names, postal addresses and similar free-form personal data are not detected.
- Text inside images, audio and files is not read. Model reasoning blocks are not changed, because providers sign them.
- `standards` on a template names the related risk or regulation. It is not a compliance claim.

### API

- `GET /v1/guardrails/templates?ai_system_id=` (`policies:read`)
- `PUT /v1/guardrails/templates/{key}/configuration` (`policies:write`, audited)
- `DELETE /v1/guardrails/templates/{key}/configuration?ai_system_id=` (`policies:write`, audited)
- `POST /v1/guardrails/test` (`policies:read`, stores nothing)

```json
{
  "mode": "ENFORCE",
  "ai_system_id": null,
  "settings": {"action": "MASK", "surfaces": ["INPUT", "OUTPUT"], "mask_style": "LAST4"}
}
```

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

Both need a valid `X-Rai-Runtime-Credential` header, or a signed-in user with `policies:read`.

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
