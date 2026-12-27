# Runtime sandbox and peer trust (RAI-WP64)

Core governance binding for **isolated execution** of agent tool actions, **basic peer trust** between runtime identities, and **kill-switch fail-closed** behavior.

**This is not a container or VM.** RaiCentral never runs the tool in isolation. It decides whether a tool call may go ahead, from the arguments of that call. Something the arguments do not show (what a script does once it runs, a symbolic link inside an allowed folder) is not stopped here. For real isolation, run the agent in a container with its own network and file limits, and use a sandbox session as a second layer.

## What an open session enforces

While a runtime identity has an open session, every MCP or tool call it makes through RaiCentral (`/v1/runtime/actions/*`, the MCP gateway, client hooks and framework events) is checked against the session's profile:

| In the arguments | Checked against |
|---|---|
| A path field (`path`, `file_path`, `cwd`, ...) or a `file:` URL | `allowed_path_roots` |
| A URL value, or a `url`, `host` or `endpoint` field | `network_mode` and `network_allowlist` |
| A `command`, `cmd`, `shell` or `script` field | `allow_shell` |

A call outside the profile is denied with `SANDBOX_DENIED`, and the receipt says why. If several sessions are open, all of them apply. An error during the check denies the call with `SANDBOX_UNAVAILABLE`. An identity with no open session is not restricted by this feature.

URLs inside longer text and commands inside free text are not detected. Model calls through the provider proxy are not checked.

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
- `POST /authorize` (try one action against a session; open sessions are enforced without calling this)

## Console

Risk → **Runtime Sandbox** lists profiles, sessions, and recent peer-trust receipts.

## Dependencies

- RAI-WP04 bypass prevention (attestation `BYPASS_DETECTED` denies peer trust)
- RAI-WP10 runtime identity / delegation model
- Existing emergency controls under Risk

## Non-goals

- Full PKI mesh or continuous enterprise isolation (premium)
- Replacing container isolation or network enforcement
