# RaiCentral Endpoint Agent: design

**Status:** proposed. Nothing in this document is built yet.

## 1. Summary

The Endpoint Agent is a desktop app that intercepts AI traffic at the operating system's network layer. Users do not configure Claude Code, Cursor or ChatGPT one by one. The agent redirects connections to known AI hosts into a local process, applies RaiCentral policies there, then forwards the request to its original destination with the user's own credentials.

Three decisions shape the rest:

1. **Policy runs on the device.** Prompts and user tokens do not pass through the RaiCentral server. The server supplies policy and receives metadata.
2. **Reading content requires a locally trusted certificate.** Network redirection alone exposes the process, destination and traffic volume, not the model or prompt.
3. **We prove interception before writing drivers.** Phase 0 uses mitmproxy's local capture mode. Native network components start only if that phase passes.

## 2. Scope

**Goals**

- Detect the application, provider, model and prompt for supported AI traffic.
- Apply model allow-lists, sensitive-data rules and size limits before a request leaves the device.
- Keep streaming, tool use and sign-in working as they do without the agent.
- State the actual coverage of each application. Never show "protected" when only metadata is visible.

**Non-goals for the first release**

- Decrypting traffic that is not on the AI host list.
- Defeating certificate pinning, or patching or injecting code into other applications.
- Covering models that run inside an application's own process. They produce no network traffic.
- Stopping a user with administrator rights from removing the agent. That needs device management (MDM).
- Holding back streamed responses. The first release observes them.

## 3. Architecture

```mermaid
flowchart LR
  App[AI application] --> R[OS redirector]
  R -->|AI host| P[Local proxy]
  R -->|any other host| N[Internet, untouched]
  P --> E[Policy engine]
  E -->|allow or rewrite| U[Original provider]
  E -->|block| App
  U -->|stream| P --> App
  P -.metadata.-> Q[Local queue]
  Q -.-> S[RaiCentral server]
  S -.signed policy.-> E
```

| Component | Responsibility | Privilege |
|---|---|---|
| OS redirector | Select connections by host and process, pass them to the proxy with the original destination | System |
| Local proxy | TLS, HTTP/1.1, HTTP/2, SSE and WebSocket relay | Unprivileged service |
| Provider parsers | Extract model, prompt text and tools from each request format | In the proxy |
| Policy engine | Return allow, mask or block | In the proxy |
| Sync client | Enrol the device, fetch policy, upload metadata | Unprivileged |
| Tray app | Status, notifications, pause, coverage and consent | User |

The redirector contains no parsing or policy code, which keeps the privileged part small.

### OS redirector

| Platform | Mechanism | Distribution requirement |
|---|---|---|
| macOS | Network Extension, transparent proxy provider | Apple entitlement, Developer ID signing, notarization, user or MDM approval |
| Windows | Windows Filtering Platform callout driver | Signed driver, administrator install |
| Linux | nftables TPROXY, or eBPF | root |

The redirector must:

- Exclude the agent's own outbound traffic, or it will loop.
- Match the host from TLS SNI. Match by process as well when SNI is missing or encrypted.
- Block UDP 443 to listed hosts, so applications using HTTP/3 fall back to TCP.
- Handle loopback separately for local model servers such as Ollama. Redirect only configured ports.

### TLS

For each connection to a listed host, the proxy presents a leaf certificate signed by a CA created on that device.

- The CA is unique per device. Its private key is non-exportable where the OS allows it, and is never uploaded.
- The CA carries name constraints limited to the AI host list, where the platform enforces them.
- The proxy validates the real server certificate normally. An invalid upstream certificate fails the connection.
- Uninstall removes the CA from the trust store.

If an application rejects the certificate, the agent records `TLS_REJECTED` and uses metadata-only mode for that application and host. Policy then decides whether to pass or block the connection.

## 4. Request lifecycle

1. The redirector hands over the connection, process identity and original destination.
2. The proxy ends TLS and reads the request, up to a size limit.
3. A parser matches host, path and content type. If none matches, the request is `UNPARSED` and follows the unparsed-traffic policy.
4. The engine checks the model, the size and then the content.
5. **Allow:** forward the original bytes, unmodified. **Mask:** forward the rewritten body. **Block:** return an error in the provider's own format and show a notification.
6. Forward the user's `Authorization`, `x-api-key` and provider headers unchanged. Never log or store them.
7. Relay the response chunk by chunk with no buffering. Observe a copy.
8. Queue a metadata event.

### Blocking

A block must be readable in the application and must not cause retries. For Anthropic, return HTTP 403 with:

```json
{"type":"error","error":{"type":"permission_error","message":"Blocked by RaiCentral: payment card number detected. Remove it and try again."}}
```

The existing gateway returns `rai_gateway_error` in its own shape (`provider_gateway/errors.py`), so the agent needs a formatter per provider. Phase 0 must confirm how each client displays and retries it.

A blocked message can stay in the client's history and be sent again on every later turn, which would leave the session stuck. Phase 0 must check this. The message must tell the user how to recover, for example by rewinding or starting a new session.

### Masking

One-way masking is unsafe for coding agents. If an email in a source file becomes `[EMAIL]`, the model can write `[EMAIL]` back to the file, or send an edit that matches nothing.

- Default to `OBSERVE` for personal data and `BLOCK` for high-confidence secrets.
- Do not enable `MASK` for coding tools until reversible masking exists: a stable token per value, restored in the response, including inside streamed tool arguments split across chunks.
- Masking must be deterministic for a whole conversation. Clients resend history, and a changed prefix loses the prompt cache and can invalidate signed thinking blocks. Pin the policy revision per conversation for masking. Apply new blocking rules immediately.

## 5. Policy

The first release has three policies:

| Policy | Example | Action |
|---|---|---|
| Model allow-list | Allow only approved models | Observe or block |
| Sensitive data | Secrets, payment cards, national IDs | Observe or block; mask later |
| Request size | Maximum prompt size | Observe or block |

Each policy can be scoped by application and provider. New installations start in `OBSERVE`.

### Failure behaviour

| Failure | Default | Managed option |
|---|---|---|
| Server unreachable | Use last signed policy | Block after a set policy age |
| Engine error or timeout | Allow and record | Block |
| Request not parsed | Allow and record | Block |
| Certificate rejected | Allow, metadata only | Block |
| Proxy crashed | Redirector passes traffic directly | Block listed hosts |

### Performance

The current `GuardrailEngine` was measured on synthetic text in a Linux container, with median of five runs:

| Prompt | 13 pattern templates | All 30 templates |
|---|---:|---:|
| 2 KB | 2 ms | 5 ms |
| 20 KB | 22 ms | 50 ms |
| 200 KB | 216 ms | 502 ms |
| 800 KB | 869 ms | 2,056 ms |

Cost grows with size, and clients resend history on every turn. The agent therefore caches findings per message, keyed by a keyed hash of the content plus policy revision, and scans only new messages. The cache lives in memory only.

**Target:** under 50 ms added at p95 for a typical turn, and no measurable delay between streamed chunks. Phase 0 measures this on real devices.

## 6. Application coverage

These are expectations to test, not verified results.

| Application | Expected coverage | Main risk |
|---|---|---|
| Claude Code | Full request parsing | Low: documented API, trusts the OS certificate store by default |
| Tools and scripts using provider SDKs | Full request parsing | Runtimes with their own CA bundle, such as Python |
| Ollama, LM Studio server | Full request parsing | Loopback interception |
| Claude Desktop, ChatGPT Desktop | Unknown | Undocumented formats, possible pinning |
| Cursor | Unknown | Requests go to Cursor's servers in its own format |
| Models inside an app process | None | No network traffic |

The tray app and console show one state per application: `ENFORCED`, `OBSERVED`, `METADATA_ONLY`, `UNSUPPORTED`.

Undocumented formats change without notice. Their parsers ship as versioned updates, and a failure to parse becomes `UNPARSED`, never a broken request. Review each vendor's terms before supporting its consumer application commercially.

## 7. Fit with the existing code

| Need | Existing code | Change |
|---|---|---|
| Content detection | `guardrails/engine.py`, `detectors.py`, `templates.py` | Extract into a package. These run without a database, but importing `rai_gateway.guardrails` pulls in server dependencies |
| Request parsing | `provider_gateway/adapters/` | Reuse the parsing logic, separated from server settings and routes |
| Tool control | `client_hooks/` | Keep. Hooks can stop a tool call; the network layer sees it only in the model's response |
| Device identity | `identity/` runtime identities and credentials | Add a device type and enrolment flow |
| Policy delivery | `GET /v1/guardrails/templates` needs a user permission | Add a signed, device-authenticated policy bundle endpoint |
| Metadata ingest | `POST /v1/network-observation/events` uses one shared token | Add a device-authenticated endpoint. Never ship the shared token to devices |
| Host list | `network_enforcement/provider_destinations.py` covers provider APIs | Add consumer application hosts, delivered in the bundle |

Traffic does not go through `ProviderProxy`. It replaces the caller's credentials with server-side keys, which would break subscription sign-ins.

### New server endpoints

| Endpoint | Purpose |
|---|---|
| `POST /v1/endpoint-agents/enroll` | Exchange a one-time code for a device credential |
| `GET /v1/endpoint-agents/policy` | Signed bundle, with ETag |
| `POST /v1/endpoint-agents/events` | Batched, idempotent metadata |
| `POST /v1/endpoint-agents/heartbeat` | Version, policy revision and coverage |

### Event

```json
{
  "event_id": "uuid",
  "observed_at": "2026-12-28T10:00:00Z",
  "application": "claude-code",
  "provider": "anthropic",
  "model": "claude-opus-5-6",
  "decision": "BLOCK",
  "coverage": "ENFORCED",
  "findings": [{"template_key": "pii", "detector": "payment_card", "count": 1}],
  "request_bytes": 20480,
  "overhead_ms": 24,
  "policy_revision": 12
}
```

Events contain no prompt text, matched values, credentials or full URLs.

## 8. Security and privacy

| Threat | Control |
|---|---|
| Stolen device CA key | Unique per device, OS key storage, name constraints, short leaf lifetime |
| Local process abuses the proxy | Accept only redirected connections; authenticate the redirector-to-proxy channel |
| Forged policy | Signed bundle, pinned public key, reject older revisions |
| Malicious update | Signed updates, staged rollout |
| Prompt leakage through logs | No body or header logging, crash dumps disabled in the proxy, tests with canary secrets |
| Excess surveillance | Fixed host list shown to the user, visible status, consent or documented company policy |
| Agent removed or paused | Missed heartbeat visible in the console; prevention needs MDM |

Prompt capture is off. If added later it must be opt-in, with its own retention setting and access permission.

## 9. Delivery

### Phase 0: prove it

mitmproxy local capture plus the extracted engine. This is a test harness, not a product.

Pass criteria for Claude Code, on macOS and Windows:

- Model and prompt are extracted for API-key and subscription sign-in.
- A test card number is blocked before it leaves the device, with a readable message and no retry loop.
- Streaming, tool use, long sessions and cancellation work as they do without the agent.
- The performance target is met.
- Other hosts are not decrypted.

For ChatGPT Desktop, Claude Desktop, Cursor and Ollama, record only whether the certificate is accepted and the prompt is readable.

**Decision:** if Claude Code fails, fall back to managed per-application configuration. If only Claude Code and SDK tools pass, reconsider whether native drivers are worth their cost.

### Phase 1: local agent

One platform, chosen from customer demand. Native redirector, local proxy, tray app, three policies, `OBSERVE` by default, no server required.

### Phase 2: managed

Enrolment, signed policy, metadata, console coverage view and MDM packages.

### Phase 3: expand

Second platform, reversible masking, streamed response enforcement and more application parsers.

## 10. Open decisions

| Decision | Recommendation |
|---|---|
| First customer: individuals or companies | Companies: MDM solves certificate trust, consent and tamper resistance |
| First platform | The one your first pilot customer uses |
| Default on failure | Allow for individuals; configurable for companies |
| Proxy language after phase 0 | Rust for the proxy, with detector behaviour checked against the Python engine by shared test vectors |
| Interface | Tauri tray app |
