# Native framework integrations (RAI-WP26)

**Status:** Core  
**Depends on:** RAI-WP09 (message interception), RAI-WP10 (delegation interception), RAI-WP16 (ACS)

RaiCentral ships ACS-backed adapters for five agent frameworks so **messages, tool calls, and handoffs** cannot bypass server-side governance.

| Framework id | Display name | Primary hooks |
|---|---|---|
| `openai_agents` | OpenAI Agents SDK | `input_guardrail`, `before_tool_call`, `agent_handoff` |
| `langgraph` | LangGraph | `before_model`, `before_tool`, `before_send` |
| `google_adk` | Google ADK | `before_model_callback`, `before_tool_callback`, `before_agent_transfer` |
| `crewai` | CrewAI | `before_llm_call`, `before_tool_call`, `before_delegation` |
| `microsoft_agent` | Microsoft Agent Framework | `before_invoke`, `before_function_invoke`, `before_handoff` |

## Design rules

1. Every integration maps native events to ACS operations `MESSAGE`, `TOOL_HOOK`, or `HANDOFF`.
2. Server ACS decisions are authoritative. Client preferred `ALLOW` hints are ignored when they conflict.
3. Side effects must call `assert_executable(correlation_id)` after a successful authorize. Skipping authorize or ignoring DENY raises `BypassAttemptError`.
4. Framework SDK packages are **optional**. Adapters accept dict-shaped events so Core does not hard-depend on third-party frameworks.
5. No premium license gate on the control path.

## Minimal usage

```python
from rai_gateway.agent_control import AgentControlAdapter
from rai_gateway.framework_integrations import (
    NativeEventKind,
    NativeFrameworkEvent,
    BypassAttemptError,
    create_framework_integration,
)

# `adapter` is an AgentControlAdapter (or any ControlEvaluator)
integration = create_framework_integration("langgraph", adapter)

event = NativeFrameworkEvent(
    framework="langgraph",
    kind=NativeEventKind.TOOL.value,
    event_name="before_tool",
    correlation_id="run-42-tool-1",
    payload={
        "tool": "search",
        "parameters": {"q": "inventory"},
        # When not using live enforcement, tests may inject:
        # "authoritative_effect": "ALLOW",
    },
)

decision = integration.authorize(event)
if not decision.allowed:
    # Use decision.native_response for framework-specific interrupt/block fields.
    raise RuntimeError(decision.human_explanation)

try:
    integration.assert_executable(event.correlation_id, action="tool")
except BypassAttemptError:
    raise

# Only now perform the consequential side effect.
```

## Over HTTP

An agent in another process, or another language, sends the same events to the server:

```http
POST /v1/agent-control/frameworks/langgraph/events
X-RAI-Agent-Key: <agent credential>
{"kind": "TOOL", "event_name": "before_tool", "correlation_id": "run-42-tool-1",
 "payload": {"tool": "search", "parameters": {"q": "inventory"}}}
```

Tool events are decided by runtime enforcement (policy, guardrails, risk, budget, approval) with
a receipt. The tool name must match a tool on the agent's version; add `mcp_server` when two
servers have a tool with that name. Fields in which the caller claims an identity or a decision
are dropped. The answer includes `native_response` in the framework's own shape.
`GET /v1/agent-control/frameworks` lists the frameworks and their events.

## Contract tests

`rai_gateway.framework_integrations.contracts.run_all_framework_contracts()` exercises no-bypass proofs for all five frameworks (DENY blocks, client-hint ignore, execute-without-authorize fails, unsupported events fail closed).

Pytest entry point: `tests/framework_integrations/test_framework_integrations_wp26.py`.

## Relation to client hooks

Cursor / Claude Code / Gemini CLI remain under `rai_gateway.client_hooks`. WP26 covers **agent framework runtimes**, not IDE/CLI bridges. Both converge on ACS for authoritative decisions.

## Non-goals

- Pinning OpenAI Agents / LangGraph / ADK / CrewAI / Microsoft Agent Framework as required Core dependencies
- Trajectory / session observability APIs (RAI-WP28) — see `TRAJECTORY_OBSERVABILITY.md`
- Federated peer A2A trust (premium RAI-WP59)
