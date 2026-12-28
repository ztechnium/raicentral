# Gateway latency

What a governed model call waits for, and what you can change.

## Before the response

These always finish before the caller gets an answer:

1. Authentication, policy, risk and budget checks. The receipt is stored.
2. Guardrails on the prompt.
3. Content Rules on the prompt, when the agent version uses `ENFORCE`.
4. The provider call.
5. Guardrails on the response.
6. Tokens and cost, the receipt outcome and the budget reservation.
7. Content Rules on the response, when the agent version uses `ENFORCE`.

## After the response

The evidence trajectory, risk signals, search documents and evaluation records are derived
from the receipt. They are written right after the response, usually within a fraction of a
second. So a trajectory can appear a moment later than the answer, and a monitor or anomaly
rule sees an allowed call a moment later. Calls denied by identity, policy or budget checks
are still recorded before the response.

- Records of one call are written in order.
- The backlog holds 256 jobs per process. When it is full, calls write their own records
  before they answer, so nothing is dropped.
- A normal shutdown finishes the backlog (up to `PROVIDER_GATEWAY_DRAIN_SECONDS`). If the
  process is killed, the waiting trajectories are lost; receipts, tokens and cost are not.

Set `PROVIDER_GATEWAY_DEFER_EVIDENCE=false` to write everything before the response.

## Content Rules are the largest cost

Each evaluation is a call to a model. With `ENFORCE` on prompt and response the caller waits
for two of them. To reduce this:

- Use a small, fast evaluator model close to the gateway.
- Use `OBSERVE` for rules that do not need to block. They run after the response.
- Use Guardrails for what patterns can detect (personal data, secrets, injection phrases).
  They run in the gateway and take a few milliseconds.

## Database connections

A call gives its connection back while it waits for the provider or the evaluator, so
`DATABASE_POOL_SIZE` depends on the work between these waits, not on the number of open
model calls.
