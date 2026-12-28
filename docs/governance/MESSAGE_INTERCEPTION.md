# Message interception (RAI-WP09)

**Status:** Canonical Core capability  
**Package:** `rai_gateway.message_interception`

## Purpose

Every governed **INPUT** (pre-dispatch) and **OUTPUT** (pre-release) message must obtain a
server-side policy decision **before** the message is sent to a destination or released to a
sink. Decisions bind to the exact **destination + content digest**, not merely a message type.

## Mandatory gate

```text
message proposal
    → bind(destination, content) → binding_digest
    → MessageInterceptionService.intercept_input | intercept_output
    → ALLOW | DENY | REQUIRE_APPROVAL + durable receipt
    → only ALLOW may dispatch / release
```

- Fail closed if the policy evaluator raises.
- Core governance does **not** check premium entitlements.
- Receipts store digests and metadata (`HASH_ONLY`); raw bodies are not persisted by default.

## Destination / content binding

`binding_digest` covers:

- direction (`INPUT` | `OUTPUT`)
- destination digest (`kind` + `identifier` + attributes)
- content digest (SHA-256 of canonical bytes)

Approvals are valid only for that exact binding. Changing the content or destination after
approval yields `APPROVAL_BINDING_MISMATCH` (deny).

## Approval

`REQUIRE_APPROVAL` creates a pending `MessageInterceptionApproval` tied to `binding_digest`.
Resume with `resume_with_approval` (or pass `approval_id` on a new intercept) after
`grant_approval`. Rejected or pending approvals do not permit dispatch/release.

## Streaming safety

Use `StreamingSafetyGate`:

| Mode | Behavior |
|---|---|
| `BUFFERED` | Withhold all bytes until a covering `ALLOW`; `DENY` releases nothing |
| `INCREMENTAL` | Release only up to `evaluated_len - exposure_bound`; `DENY` withholds unreleased bytes |

Rules:

1. No content is released beyond the exposure bound ahead of a covering verdict.
2. A `DENY` terminates the stream and withholds everything not yet released.
3. Stream end without a covering verdict — or with an unevaluated tail — fails closed
   (`STREAM_UNEVALUATED_TAIL`).

Pending approvals belong to the agent that asked. Another agent cannot use them. An approval
answers the approval rule only: a deny rule or guardrail that applies at the time still wins.

## HTTP API

An agent asks before it sends or releases a message, with its own credential in
`X-RAI-Agent-Key`:

```http
POST /v1/agent-control/messages
{"direction": "INPUT", "destination_kind": "MODEL_PROVIDER",
 "destination_id": "gpt-governed", "content": "..."}
```

`200` means allowed. `403` carries the decision (`DENY` or `REQUIRE_APPROVAL`), the reason
and the receipt id. To resume, send the same message with `approval_id`.

| Endpoint | Permission |
|---|---|
| `GET /v1/agent-control/message-receipts` | `registry:read` |
| `GET /v1/agent-control/message-approvals` | `approvals:read` |
| `POST /v1/agent-control/message-approvals/{id}/grant` or `/reject` | `approvals:approve` |

The enabled guardrails of the agent's AI system always apply. These settings add rules:

| Variable | Meaning |
|---|---|
| `AGENT_MESSAGE_ALLOWED_DESTINATIONS` | JSON list of `KIND:identifier`. Unset allows any. |
| `AGENT_MESSAGE_DENY_PATTERNS` | JSON list of regular expressions that deny |
| `AGENT_MESSAGE_APPROVAL_PATTERNS` | JSON list of regular expressions that need approval |

An invalid pattern denies every message until it is fixed. RaiCentral decides; the agent must
wait for the answer. An agent that never asks is only stopped by the gateway and network controls.

## Service API

```python
from rai_gateway.message_interception import (
    DestinationBinding,
    MessageDirection,
    MessageInterceptionRequest,
    MessageInterceptionService,
    MessagePolicyRules,
    RuleBasedMessagePolicyEvaluator,
)

svc = MessageInterceptionService(
    db,
    evaluator=RuleBasedMessagePolicyEvaluator(
        MessagePolicyRules(
            deny_patterns=[r"exfiltrate"],
            approval_patterns=[r"wire transfer"],
            allowed_destinations={"MODEL_PROVIDER:gpt-governed"},
        )
    ),
)
result = svc.intercept_input(
    MessageInterceptionRequest(
        direction=MessageDirection.INPUT.value,
        destination=DestinationBinding(
            kind="MODEL_PROVIDER", identifier="gpt-governed"
        ),
        content="user prompt text",
    )
)
assert result.receipt_id is not None
```

## Related work

- Tool/model action enforcement remains in `runtime_enforcement` (WP01/WP03).
- Agent Control Specification (ACS) versioned adapter for MESSAGE/HANDOFF/TOOL_HOOK is RAI-WP16 (`docs/governance/AGENT_CONTROL_SPEC.md`). Native client hook prompt/output observation remains observe-only until framework adapters consume ACS.
- Programmable guardrail providers: `docs/developer/PROGRAMMABLE_GUARDRAILS.md` (RAI-WP23). Use `GuardrailMessagePolicyEvaluator` with `MessageInterceptionService`. Provider streaming settlement is WP22.
- Alembic revision `m9n0o1p2q3r4` revises `i5j6k7l8m9n0` (merge with WP08/WP11/WP39 heads after first lands).
