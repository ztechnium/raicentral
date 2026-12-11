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
