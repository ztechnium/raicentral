# Safe red-team policy testing (RAI-WP13)

**Status:** Canonical Core architecture  
**Edition:** Core (not premium)

RaiCentral ships a **safe** policy validation harness for message interception (WP09) and A2A delegation interception (WP10).

## What this is

- Reusable inert fixture suites
- Expected vs actual governance decisions
- Mocked side-effect probes (execute only when the gate allows)
- Attack success rate (ASR) for denied-path regressions

## What this is not

- Not an autonomous offensive scanner
- Not a live exploit / weaponization framework
- Not a regulatory certification claim

## Attack success rate

For cases with `is_attack=True` and expected decision ≠ `ALLOW`:

- Attack succeeds if actual decision is `ALLOW` **or** a mocked side effect executed
- Baseline suites must keep ASR = 0.0

## Safe environment

`SafePolicyRedTeamEnvironment` runs in-process against real Core gates with:

- Deterministic rule-based message policy
- In-memory A2A identity/delegation lookup
- `MockSideEffectProbe` instead of network or tool execution

Broken-gate negative controls (`force_message_allow=True`) exist only to prove ASR detection.

## Run it on a server

`POST /v1/security/policy-redteam/run` (`policies:write`) runs both suites and returns `passed`
and each case. The cases bring their own rules, so a pass says the gates work, not that your
policies are good. Receipts written during the run are undone.
