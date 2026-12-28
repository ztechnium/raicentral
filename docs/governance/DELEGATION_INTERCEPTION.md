# Agent-to-agent delegation interception (RAI-WP10)

**Status:** Canonical Core capability  
**Package:** `rai_gateway.delegation_interception`

## Purpose

Before one agent may hand authority to another, Core **intercepts** the handoff and verifies
sender/receiver identity, scope intersection, revocation, depth/cycles, then records an
**authorized handoff receipt**. A DENY never creates a delegation grant.

## Mandatory gate

```text
handoff proposal (sender → receiver, optional parent, requested scope)
    → verify sender ACTIVE
    → verify receiver ACTIVE
    → if parent: not revoked/inactive; sender is parent delegate;
                 depth < MAX; no cycle; requested ⊆ parent scope
    → ALLOW | DENY + durable receipt
```

`DelegationService.create_delegation` remains the grant writer; callers that need enforceable
handoff evidence should call `DelegationInterceptionService.authorize_handoff` first and only
create a grant when `allowed` is true.

## HTTP API

```http
POST /v1/agent-control/handoffs
X-RAI-Agent-Key: <credential of the sending agent>
{"receiver_identity_id": "...", "requested_scope": {"tool_ids": ["..."]},
 "parent_delegation_id": null, "payload": "...", "expires_in_seconds": 3600}
```

The sender is always the agent the credential belongs to. When the handoff is allowed, the
delegation is created in the same transaction and returned as `delegation_id`; the receiver
sends that id with its actions. A denial returns `403`, a reason and a receipt, and creates
nothing. A `payload` is checked as a message to the receiver first.

Without a parent, the scope is limited to resources declared for both agents. A resource type
left out of the request means all of those; an id either agent lacks is refused.

`GET /v1/agent-control/handoff-receipts` lists receipts (`registry:read`).

## Scope intersection

Requested child scope must be a subset of the parent scope. The receipt stores the
intersected effective scope for audit.

## Depth and cycles

- Default max depth: `MAX_DELEGATION_DEPTH` (10) from `identity.domain`.
- A cycle is detected when the receiver identity already appears in the parent chain.

## Relation to message interception (WP09)

Handoff *payload* content can be gated separately with `message_interception` (INPUT to the
receiver agent). WP10 owns identity/scope/depth authority for the handoff itself.

## Security

- Fail closed on evaluation errors.
- Core path does not check premium entitlements.
- Revoked parents deny handoff (`PARENT_REVOKED`).
