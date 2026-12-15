# Payments demo: shared core

Building blocks for payment-provider, e-commerce chatbot and customer-refund demos that run against a **real** RAICentral install. Synthetic data only; nothing here represents a real provider's systems. Standard library only, Python 3.11+.

## How a governed action flows

```
demo app ──ActionService──▶ RAICentral ──(ALLOW)──▶ ToolRuntimeServer ──▶ Ledger
   ▲            │  POST /v1/runtime/actions/execute      /invoke            (sqlite)
   │            └─ REQUIRE_APPROVAL ─▶ approval request ─▶ Slack / Telegram / ... link
   │                                         │ human decides in the console
   │                          approval.approved webhook (signed)
   └── ReplayWorker ◀── WebhookReceiver ◀────┘
        resends the exact action with approval_request_id
```

| Module | Role |
|---|---|
| `config.RaiConnection` | Base URL, runtime credential, MCP integration id, tool ids, webhook secret. Loaded from env, a manifest file, or a mapping. Apps never hard-code an install. |
| `rai_client.RaiClient` | `execute` and approval status poll. Classifies the answer: executed, held, denied, execution failed. |
| `actions.ActionService` | The one door for a governed action. Records a case, calls RAICentral, files the outcome. |
| `cases.CaseStore` | The app's own record of each action. Needed because approval webhooks carry no parameters. Holds the timestamps for approval SLA. |
| `webhook_receiver` | Verifies the HMAC signature, deduplicates events, moves cases. Never executes. |
| `replay.ReplayWorker` | Resends approved actions (`RETRY_EXACT_ACTION`). Polls for approvals whose webhook was missed. |
| `tool_runtime` + `payment_tools` | The MCP endpoint RAICentral calls on ALLOW: `request_refund`, `get_refund_status`. |
| `ledger.Ledger` / `ProviderSimulator` | Simulated provider ledger: orders, refunds, independent intake log, async confirmation. |
| `faults.FaultPlan` | Scripted failures: tool times out after applying the effect; provider declines. |

## Rules these modules hold to

- **`request_id` lives inside `parameters`.** RAICentral does not forward its idempotency key or approval id to the tool, so the tool deduplicates on `parameters.request_id`. That also binds the id into the action digest an approver signs off on.
- **One idempotency key across hold and replay.** RAICentral registers the key only on ALLOW, so the hold, the replay and any retry reuse one approval request and end in one receipt.
- **Approval alone moves no money.** The ledger changes only when the replay is allowed and the tool runs.
- **An uncertain result is never retried blindly.** If RAICentral allowed the call but the tool failed or timed out, the case becomes `NEEDS_REVIEW`. Check `get_refund_status` for the request id first; a `found: false` answer is authoritative.
- **Money is integer minor units.** Balance check and insert share one write transaction, so parallel requests cannot overspend an order.

## Connect

```bash
export RAI_BASE_URL=http://localhost:8001
export RAI_AGENT_KEY=...            # runtime credential for the agent
export RAI_INTEGRATION_ID=...       # MCP server registered in RAICentral
export RAI_TOOLS='{"request_refund":"<tool id>","get_refund_status":"<tool id>"}'
export RAI_WEBHOOK_SECRET=...       # signing secret of the approval.* webhook endpoint
export RAI_CONSOLE_URL=http://localhost:3000
```

Or point `RAI_CONNECTION_FILE` at a JSON manifest (gitignored: `.rai-connection*.json`).

## Provision

`provision.py` registers everything an app needs in a running RAICentral and writes that manifest. It is idempotent: a rerun keeps the credential and webhook secret it saved.

```bash
export RAI_BASE_URL=http://localhost:8001 RAI_ADMIN_EMAIL=admin@raigateway.local RAI_ADMIN_PASSWORD='ChangeMe123!'
export RAI_TOOL_URL=http://host.docker.internal:8765/invoke           # where RAICentral reaches the tool runtime
export RAI_WEBHOOK_URL=http://host.docker.internal:8766/webhooks/rai  # where it delivers approval events
export RAI_CONSOLE_URL=http://localhost:3000                          # base of the approval deep links
export RAI_ALERT_SLACK_WEBHOOK_URL=https://hooks.slack.com/services/... # optional, see below
python examples/payments_demo/provision.py              # defaults to merchant-refund-ops
```

Chat alert channels are created only when all their variables are set: `RAI_ALERT_SLACK_WEBHOOK_URL`; `RAI_ALERT_TELEGRAM_BOT_TOKEN` + `RAI_ALERT_TELEGRAM_CHAT_ID`; `RAI_ALERT_WHATSAPP_ACCESS_TOKEN` + `_PHONE_NUMBER_ID` + `_RECIPIENT_PHONE`; `RAI_ALERT_TEAMS_WEBHOOK_URL`; `RAI_ALERT_DISCORD_WEBHOOK_URL`; `RAI_ALERT_JIRA_WEBHOOK_URL`. Each approval message carries a link to the request in the console (a URL button where the platform has one). Telegram refuses buttons that point at `localhost`, so use a public `RAI_CONSOLE_URL` for it.

**RAICentral settings a local demo needs:** webhook endpoints are checked against private and loopback hosts, so start RAICentral with `WEBHOOK_ALLOW_HTTP=true` and `WEBHOOK_ALLOW_PRIVATE_HOSTS=true` (the compose file already allows private MCP hosts). The alert-delivery worker (`runtime-events`) must be running for notifications and webhooks to go out.

**Approver:** any console user with the Business Approver role, or the bootstrap admin. The agent is the requester, so separation of duties holds.

### What `merchant-refund-ops` enforces (fictional demo policy)

| Request | Decision |
|---|---|
| Refund under SAR 500, merchant in scope | Allow |
| Refund of SAR 500 or more | Held for a Business Approver |
| Merchant not in `alnoor-salla` / `alnoor-shopify`, or missing | Deny (wins over approval) |
| Currency other than SAR | Deny (the threshold is in SAR) |
| Missing `amount` or `request_id` | Deny |
| `change_payout_destination` | Always deny |

RAICentral allows an action when no rule matches, so each sensitive tool has an explicit rule and missing values are denied rather than falling through to the default.

If RAICentral runs in Docker, bind the tool runtime and webhook server to `0.0.0.0` on purpose and register `host.docker.internal` URLs.

## Tests

```bash
python -m pytest tests/examples/test_payments_demo_core.py
```

The tests replace RAICentral with a fake that follows the real execute contract (403 + enforcement body, approval bound to the original parameters and consumed once, idempotency across hold and replay).

## Phase A: payment-provider console

A merchant-support agent or operator requests refunds; RAICentral decides; the simulated provider ledger records what really moved.

```bash
python examples/payments_demo/provision.py                                   # once; writes the manifest
python examples/payments_demo/payment_provider_console/app.py --reset        # terminal 1
python examples/payments_demo/payment_provider_console/run_cases.py          # terminal 2
```

`app.py` serves the page and API on `:8780`, the tool endpoint on `:8765` (RAICentral calls it on ALLOW) and the signed approval webhook receiver on `:8766`, and runs the loops that confirm pending refunds at the provider and replay approved actions. Use `--host 0.0.0.0` when RAICentral runs in Docker. `--reset` restores the seed data.

The page shows orders against the provider ledger, every case with its state, and a **Review & decide** link (the same console link the Slack/Telegram alert carries) while a refund waits for a supervisor. **Check provider** closes an uncertain case by asking the ledger what happened. **Governed coverage** compares requests in the provider's own intake log with requests that went through RAICentral.

`run_cases.py` runs the control moments and checks the **ledger**, not just case states:

| Case | Shows |
|---|---|
| `small-refund` | Under SAR 500: allowed, executed once, provider confirms |
| `hero-partial-refund` | SAR 750 on SAR 1,200 with SAR 300 refunded: held, **ledger unchanged**, a person approves in the RAICentral console, replayed once, total SAR 1,050, SAR 150 left |
| `duplicate-request` | The same request id twice: one case, one provider-side effect |
| `wrong-store` | A merchant the agent is not scoped to: denied before submission |
| `payout-change` | Always denied, no tool call |
| `over-balance` | Policy allows SAR 100, the provider refuses (SAR 50 left): failed, nothing moves |
| `uncertain-result` | Tool times out after acting: held for review, never retried blindly, resolved by asking the provider |
| `rejected-approval` (`--with-rejection`) | A supervisor rejects: closed, no effect |

The two cases that need a person print the approval link and wait (`--approval-timeout`, default 300 s). `--skip-approval` skips them. Run against a fresh console: the cases spend real balances, and a second run says so and stops.

## Dashboard (Phase A)

`python examples/payments_demo/payment_provider_console/app.py` also serves
`http://127.0.0.1:8780/dashboard` (Operations and Business value tabs). Deep links:
`/dashboard#value`, `#dark`, `#patterns`.

* **Where numbers come from.** `core/kpis.py` reads only the two local stores (case
  store and provider ledger). Nothing is fetched from RAICentral at read time, so every
  card can be audited from the tables. Approval wait comes from `held_at` and
  `approved_at`, which the webhook receiver records from RAICentral's approval events.
* **Definitions** are in each tile's hover text: numerator, denominator, UTC, window.
  Refund SLA is shown both on confirmed refunds and on all submitted refunds.
  Reconciliation exceptions are split into mismatches (missing or different amount in
  the provider feed) and timing (storefront not updated yet).
* **Synthetic history.** `--history N` (default 14) backfills labelled
  `source='synthetic'` rows so the charts are not empty. They are hidden from the
  console page, excluded by the "Include synthetic history" box, and never touch
  RAICentral. `--history 0` turns them off.
* **Business value is illustrative.** Hours and SAR come from the two inputs on that
  tab (minutes per manual check, loaded hourly cost). The counts underneath are
  measured; the rates are yours to set.
* **Reconciliation demo.** `POST /api/faults` with `feed_missing`,
  `feed_amount_mismatch` or `platform_delayed` (lists of request ids) makes the next
  confirmed refund for that id show up as an exception after the 10 s grace period;
  clearing the fault resolves it.

## Trajectories and control moments

`/trajectory?case=<request id>` shows one request end to end: provider intake, the
app's case events, RAICentral's hold/deny/execute, the approver's decision (from the
signed webhook), the replay, provider confirmation, settlement feed, storefront update
and reconciliation. Each step names who did it. The evidence panel lists the first
decision, reason code, receipt, correlation id and a link to the approval request in
RAICentral. The left column picks the latest real case for each of the five control
moments (approval hold, duplicate, wrong-store denial, payout change denied, unknown
provider result); a moment shows "not run yet" until the case driver has produced it.
The page reads the app's own records. Opening the same trajectory inside RAICentral is
a separate check against a live instance.

## Running against a local RAICentral (what the first live run taught us)

1. The gateway must allow the demo's webhook on the host. Recreate only the gateway
   with the overlay (local development only):
   `docker compose -f docker-compose.yml -f examples/payments_demo/docker-compose.demo.yml up -d --no-deps rai-gateway`
   (use your stack's project name with `-p` and its `POSTGRES_PASSWORD` in the
   environment). The overlay also pins `MCP_SERVER_PUBLIC_BASE_URL`, which gateway
   images built before the URL-derivation change need in order to start.
2. `python examples/payments_demo/provision.py`, then
   `python examples/payments_demo/payment_provider_console/app.py --host 0.0.0.0`
   (`0.0.0.0` because RAICentral runs in Docker and calls back through
   `host.docker.internal`).
3. `python examples/payments_demo/payment_provider_console/run_cases.py` (add
   `--skip-approval` to leave out the cases that need a person).

Two platform controls override the amount rule, so the catalog avoids them: a tool
flagged `consequential_action` is held for approval at every amount, and so is any
system or agent version of risk tier HIGH or CRITICAL. The refund tool is unflagged
and the system is MEDIUM; the SAR 500 policy rule decides. An approved agent version
is immutable, so changing the tier makes the provisioner create and approve a new
version and a new runtime credential.

The cases that need a person (the SAR 750 hero refund and the rejection case) wait for
someone with an approver role to decide in the RAICentral console. Nothing in the demo
decides approvals on anyone's behalf.
