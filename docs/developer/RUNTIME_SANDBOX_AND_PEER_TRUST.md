# Runtime sandbox and peer trust (RAI-WP64)

Core governance binding for **isolated execution** of agent tool actions, **basic peer trust** between runtime identities, and **kill-switch fail-closed** behavior.

This package does **not** ship a container/VM runtime. It authorizes actions against declared sandbox constraints and records peer-trust receipts. Escape attempts are classified and denied server-side.

## Concepts

| Concept | Description |
|---|---|
| Sandbox profile | Named constraint set: path roots, network allowlist/deny-all, shell/env/process flags |
| Sandbox session | Binding of a runtime identity (optional peer) to a profile |
| Peer trust receipt | Result of mutual verification (`TRUSTED` / `DENIED`) with reason codes |
| Authorize | Kill-switch gate + escape classification for a proposed action |

## Kill switch signals (fail closed)

Session open and authorize DENY when any of:

- Runtime identity status is not `ACTIVE` (including emergency suspend)
- Linked AI system status is `STOPPED`
- Risk state dimension `emergency_stopped` is true for the AI system

## Escape classes

- `PATH_ESCAPE` — path outside allowed roots (including `..` traversal)
- `NETWORK_ESCAPE` — host not allowed under `DENY_ALL` / `ALLOWLIST`
- `SHELL_ESCAPE` — shell when `allow_shell` is false
- `ENV_ESCAPE` — env read when disallowed (or blocked keys)
- `PROCESS_ESCAPE` — process spawn when disallowed

## API

Prefix: `/v1/runtime-sandbox`

- `GET|POST /profiles`, `GET /profiles/{id}`
- `GET|POST /sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/close`
- `POST /peer-verify`, `GET /peer-receipts`
- `POST /authorize`

## Console

Risk → **Runtime Sandbox** lists profiles, sessions, and recent peer-trust receipts.

## Dependencies

- RAI-WP04 bypass prevention (attestation `BYPASS_DETECTED` denies peer trust)
- RAI-WP10 runtime identity / delegation model
- Existing emergency controls under Risk

## Non-goals

- Full PKI mesh or continuous enterprise isolation (premium)
- Replacing network enforcement or ACS TOOL_HOOK wiring (callers may invoke authorize)
