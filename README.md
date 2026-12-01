<p align="center">
  <img src="docs/public/images/raicentral-logo.png" alt="RaiCentral" width="320">
</p>

# RaiCentral Community Edition

[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/17338/badge)](https://www.bestpractices.dev/projects/17338)
[![CodeQL](https://github.com/ztechnium/raicentral/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/ztechnium/raicentral/actions/workflows/codeql.yml)

Open-source runtime governance for AI agents, powered by [Ztechnium](https://ztechnium.com).

**The problem:** AI agents now call tools, change records and spend money, but their ownership, permissions and policies usually live in documents that nothing checks when an agent acts. Logs, approvals and model costs sit in separate systems, so no one can show what an agent did, why it was allowed, or what it cost.

**What RaiCentral does:** it is the decision point between your agents and the systems they act on. You register each AI system and agent, name who is accountable, and define what it may do. Before a governed action runs, your application asks RaiCentral, which checks it against policy, budgets and human-approval rules and returns allow, deny or "needs approval". Every decision produces a receipt that links the outcome and its cost, so reviewers can trace what happened.

- **Website and documentation:** [raicentral.com](https://raicentral.com) · [docs](https://raicentral.com/docs)
- **Get it:** clone this repository and follow [Run with Docker](#run-with-docker), or the [quickstart](https://raicentral.com/docs/quick-start)
- **Report a bug or request a feature:** [GitHub issues](https://github.com/ztechnium/raicentral/issues/new/choose)
- **Contribute:** [CONTRIBUTING.md](CONTRIBUTING.md)

<p align="center">
  <img src="docs/public/images/hero-blocked-tool-call.gif" alt="An agent tries to call transfer_money through the RaiCentral gateway. The call is blocked by the Block money transfers rule, then the trajectory shows the policy decision and the evidence records." width="960">
</p>

<p align="center"><sub>An agent's <code>transfer_money</code> call is blocked before it runs, then the decision is traced in the trajectory and its evidence. <a href="docs/public/images/hero-blocked-tool-call.mp4">MP4 version</a></sub></p>

<details>
<summary>Screenshots</summary>

| Blocked tool call | Policy decision in the trajectory | Evidence records |
|---|---|---|
| ![The chat playground shows dummy.transfer_money BLOCKED with POLICY_DENIED](docs/public/images/tool-call-blocked.png) | ![The trajectory timeline with the Policy Evaluated event selected, showing the matched rule](docs/public/images/trajectory-policy-decision.png) | ![The Evidence tab listing evidence records with source, assurance and integrity digest](docs/public/images/evidence-records.png) |

</details>

This edition is a single instance for one organization, run on your own infrastructure. It is not a hosted multi-organization service: the console has no company signup and no organization switcher. Sign in, invite teammates, and use the console.

The current release is **1.0.2** ([changelog](CHANGELOG.md)). It meets the [OpenSSF Best Practices](https://www.bestpractices.dev/projects/17338) passing criteria; that is not a compliance certification or attestation. [Current status](docs/releases/SYSTEM_STATUS.md) describes what the code implements today.

## What you need

- Docker Desktop with Docker Compose, for the simplest run
- Or, for a local process: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 22+, pnpm 9+, and Docker for PostgreSQL and Redis

## Run with Docker

From the repository root.

**Windows (PowerShell)**

```powershell
Copy-Item .env.example .env
docker compose up --build
```

**macOS or Linux**

```bash
cp .env.example .env
docker compose up --build
```

Wait until the API reports healthy. Then open the services:

| Service | URL |
|---|---|
| Sign-in page | http://localhost:3000 |
| API | http://localhost:8001 |
| Health | http://localhost:8001/health |
| PostgreSQL | `localhost:5434` (`rai_user` / `POSTGRES_PASSWORD` from `.env`) |
| Redis | `localhost:6380` |

Docker Compose requires `POSTGRES_PASSWORD`; `.env.example` sets a development value. All ports listen on `127.0.0.1` only.

### Sign in

Use the bootstrap account from `.env.example`:

- Email: `admin@raigateway.local`
- Password: `ChangeMe123!`

The first page is the login form. After sign-in you land on the dashboard or the in-app welcome. A fresh database has system roles, one governance profile, and that admin. It does not load sample policies or customer data.

Invite more people from **Team & roles**. There is no public registration page.

These development settings are not for a shared deployment. For a server, start from `.env.production.example`, use the production Compose override, and create the first administrator with:

```bash
docker compose exec rai-gateway rai-gateway admin create --role admin
```

Details are in [Deploy with Docker](docs/deployment/docker.md#production-installation).

Stop the stack with `docker compose down` from this directory.

## Run the API and UI on your machine

Use this when you want hot reload. Docker still runs PostgreSQL and Redis.

**Windows (PowerShell)**

```powershell
Copy-Item .env.example .env
docker compose up postgres redis -d
uv sync
uv run alembic upgrade head
uv run uvicorn rai_gateway.main:app --reload --app-dir src --port 8001
```

In a second terminal:

```powershell
pnpm --dir control-plane-ui install
pnpm --dir control-plane-ui dev
```

**macOS or Linux**

```bash
cp .env.example .env
make setup
docker compose up postgres redis -d
make migrate
uv run uvicorn rai_gateway.main:app --reload --app-dir src --port 8001
pnpm --dir control-plane-ui dev
```

`make dev` starts the same stack in containers with reload. The command list is in [DEVELOPMENT.md](DEVELOPMENT.md).

Sign in at http://localhost:3000 with the same bootstrap account.

## Use the examples

The examples register catalog rows in the running API, then send tool calls through policy. A local tool process on port 8765 writes tickets, orders, and audit rows only when RAI allows the action.

1. Start the community edition and confirm http://localhost:8001/health returns healthy.
2. From the repository root, run Support AI. It starts the local tool process, signs in as the bootstrap admin, registers that system, and runs its cases.

**Windows (PowerShell)**

```powershell
$env:RAI_BASE_URL = "http://localhost:8001"
$env:RAI_ADMIN_EMAIL = "admin@raigateway.local"
$env:RAI_ADMIN_PASSWORD = "ChangeMe123!"
python examples/support_ai_reference/main.py
```

**macOS or Linux**

```bash
export RAI_BASE_URL=http://localhost:8001
export RAI_ADMIN_EMAIL=admin@raigateway.local
export RAI_ADMIN_PASSWORD='ChangeMe123!'
python examples/support_ai_reference/main.py
```

When the API is running inside Docker, the tool URL must be reachable from the container:

```text
RAI_TOOL_URL=http://host.docker.internal:8765/invoke
```

When the API is running on the host, use `http://127.0.0.1:8765/invoke`. `support_ai_reference` sets the Docker form unless you override it.

3. Register the rest of the lab, then run one system:

```text
python examples/developer_lab/provision.py
python examples/sales_ai_reference/main.py
python examples/knowledge_assistant_reference/main.py
python examples/coding_agent_reference/main.py
python examples/government_assistant_reference/main.py
```

`provision.py` is idempotent. It writes runtime credentials to `examples/developer_lab/.rai-lab.json`. Do not commit that file. Workspace changes land in `examples/developer_lab/state/records.json`. An allowed case adds a row. A deny or an approval hold leaves the file unchanged.

More detail is in [examples/developer_lab/README.md](examples/developer_lab/README.md).

## What is in the tree

- **Registry** — AI systems, agents, versions, and dependency records
- **Identity** — runtime identities and credentials for agents
- **Policy and approval** — rules, obligations, and action-bound human approval
- **Runtime enforcement** — authorize or deny tool, MCP, and model actions before execution
- **Risk, evidence, and reporting** — budgets, findings, trajectories, and portfolio overview
- **Team** — one directory of people, departments, and governance roles
- **SDKs** — install [rai-python-sdk](https://github.com/ztechnium/rai-python-sdk) or [rai-typescript-sdk](https://github.com/ztechnium/rai-typescript-sdk). The `packages/` directories in this tree are mirrors, not the source of truth.
- **Console** — Next.js app in `control-plane-ui/`

## Documentation

- [Online documentation](https://raicentral.com/docs): guides, concepts and integration references
- API reference:
  - [SDK REST API (`/sdk/v1`)](https://raicentral.com/docs/rest-api), with its OpenAPI contract in [docs/api/sdk-v1-openapi.yaml](docs/api/sdk-v1-openapi.yaml)
  - [Management API](https://raicentral.com/docs/management-api) and [Decisions and errors](https://raicentral.com/docs/decisions-errors)
  - A running instance serves interactive API docs at `http://localhost:8001/docs` and the full OpenAPI schema at `/openapi.json`
- [Deploy with Docker](docs/deployment/docker.md)
- [Development guide](DEVELOPMENT.md)
- [Documentation index](docs/DOCUMENTATION_INDEX.md)
- [Integration quickstart](docs/public/getting-started/quickstart.md)
- [Contributing](CONTRIBUTING.md)
- [Maintainers](MAINTAINERS.md)
- [Security](SECURITY.md)
- [Changelog](CHANGELOG.md)
- [Licensing](LICENSING.md)
- [Open Source Policy](docs/governance/OPEN_SOURCE_POLICY.md)

## Feedback and contributing

- **Bugs and feature requests:** open a [GitHub issue](https://github.com/ztechnium/raicentral/issues/new/choose). The forms ask for what we need to reproduce or evaluate it. Search [existing issues](https://github.com/ztechnium/raicentral/issues?q=is%3Aissue) first.
- **Questions and proposals:** open an issue too. Issues are public, searchable and linkable, and anyone with a GitHub account can join the discussion.
- **Code and documentation changes:** send a pull request. [CONTRIBUTING.md](CONTRIBUTING.md) describes the process, the coding standards and the checks a change must pass.
- **Security vulnerabilities:** report them privately as described in [SECURITY.md](SECURITY.md), never in a public issue.

The project works in English: issues, pull requests, code review and documentation.

## License

RaiCentral Community Edition is open source under the [Apache License 2.0](LICENSE). You can use it, change it, and run it in production, including commercially, at no cost. See [NOTICE](NOTICE) for attribution.

Ztechnium offers paid custom implementation and support for enterprise companies. These are services under a separate agreement; they do not change this license, and nothing in this repository is held back for paying customers. [LICENSING.md](LICENSING.md) explains the details.

Each release includes an SBOM and a vulnerability report. Questions about open source compliance or security go to [opensource@ztechnium.com](mailto:opensource@ztechnium.com).
