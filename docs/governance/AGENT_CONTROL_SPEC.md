# Agent Control Specification (ACS) and Agent Hooks (RAI-WP16)

**Status:** Core  
**ACS version:** `1.0.0`  
**Spec id:** `rai.agent_control`

ACS is the versioned control contract frameworks and agent hooks use to ask RaiCentral for an **authoritative** decision before a message is dispatched, a handoff is granted, or a tool action proceeds.

Server decisions are authoritative. Client-supplied preferred effects are observational hints only and are ignored when they conflict.

## Operations (v1)

| Operation | Backing gate | Notes |
|---|---|---|
| `MESSAGE` | RAI-WP09 message interception | INPUT / OUTPUT with destination+content binding and receipts |
| `HANDOFF` | RAI-WP10 delegation interception | Sender/receiver identity, scope, depth/cycles |
| `TOOL_HOOK` | Runtime enforcement decision envelope | ACS preserves the authoritative effect; does not re-evaluate policy |

## Version negotiation

Clients send `acs_version`. Exact supported versions are accepted. Compatible major `1.x` maps to the current ACS version. Unsupported majors fail closed.

Python entry points:

- `negotiate_acs_version(requested)`
- `AgentControlAdapter.evaluate(ControlRequest)`
- `run_acs_conformance_suite(db)`

## Authoritative decisions

`finalize_authoritative_decision` builds the ACS response:

1. Normalize effect to `ALLOW` | `DENY` | `REQUIRE_APPROVAL`.
2. Force `allowed=false` for non-`ALLOW` effects.
3. Detect conflicting client hints and set `client_hint_ignored=true`.
4. Never adopt the client's preferred effect.

## Relation to existing client hooks

Cursor / Claude Code / Gemini CLI adapters in `rai_gateway.client_hooks` remain the IDE/CLI bridge. ACS is the versioned control layer those bridges and native framework integrations (WP26) converge on for message/handoff/tool control envelopes.

Native framework adapters (OpenAI Agents SDK, LangGraph, Google ADK, CrewAI, Microsoft Agent Framework) live in `rai_gateway.framework_integrations` — see `docs/developer/FRAMEWORK_INTEGRATIONS.md`.

## Conformance

The conformance suite asserts version negotiation, MESSAGE/HANDOFF/TOOL_HOOK authority preservation, and receipt presence on deny paths. Passing conformance is evidence of ACS v1 compatibility — not a product certification.

WP26 adds per-framework no-bypass contract tests on top of ACS conformance.

## Non-goals

- Programmable guardrail providers (WP23) — see `docs/developer/PROGRAMMABLE_GUARDRAILS.md`
- Premium licensing gates on the control path
