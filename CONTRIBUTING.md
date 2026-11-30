# Contributing

Thanks for helping improve the RaiCentral community edition. The project is open source under the Apache License 2.0. By submitting a contribution, you agree that your work is licensed under those terms (section 5 of the license). See [LICENSING.md](LICENSING.md).

This tree is a single-organization product. Do not add company registration, a public marketing site, an organization switcher, `X-Organization-ID`, or a second tenant key. People belong to the instance through memberships and departments. Platform roles stay separate and only authorize the admin console.

## Set up a local checkout

Follow [DEVELOPMENT.md](DEVELOPMENT.md). The short path is:

**Windows (PowerShell)**

```powershell
Copy-Item .env.example .env
docker compose up postgres redis -d
uv sync
uv run alembic upgrade head
uv run pytest
```

**macOS or Linux**

```bash
cp .env.example .env
make setup
docker compose up postgres redis -d
make migrate
make test
```

Python 3.12+, uv, Node.js 22+, and pnpm 9+ are required for the full suite. Docker is required for PostgreSQL and Redis.

Sign in at http://localhost:3000 with `admin@raigateway.local` / `ChangeMe123!` after the API is running. To try the bundled agents, follow the example steps in the [README](README.md).

## What to change

- Keep governance decisions on the server. Callers do not choose their own risk tier, approval state, or effective permissions.
- Fail closed when identity, policy, or approval state cannot be verified.
- Put schema changes in a new Alembic revision. Do not add a second schema loader.
- Do not add demo customers, transcripts, or jurisdiction dumps to the default startup path. Local credentials belong in `.env.example` and must be obviously unsafe for production.
- Do not commit `.env`, API keys, or real passwords.

## Tests are required

- Every new feature must come with automated tests that cover it.
- Every bug fix must come with a test that fails without the fix.
- Backend tests go under `tests/` (pytest). UI unit tests use Vitest and end-to-end checks use Playwright in `control-plane-ui/tests/`.
- A pull request that lowers test coverage needs a reason in its description.

## Adding a dependency

New third-party packages must follow the [Open Source Policy](docs/governance/OPEN_SOURCE_POLICY.md). In short:

- Licenses in the *allowed* list (MIT, BSD, Apache-2.0, ISC and similar) are fine. Say which license it is in the pull request.
- Licenses in the *review* list (LGPL, MPL, EPL) need approval from the OSS compliance owner before merge.
- GPL, AGPL, SSPL, BUSL, or packages with no license are not accepted without written approval.
- Do not add a package that has a known high or critical vulnerability with a fix available.
- Commit the updated lock file (`uv.lock`, `pnpm-lock.yaml`).

## Changelog

Add a line under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md) for any change a user or operator would notice.

## Checks before a pull request

```bash
make lint
make format-check
make typecheck
make migration-check
make test
```

On Windows, without `make`, run the same tools directly: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run alembic upgrade head`, and `uv run pytest`. Frontend checks use `pnpm --dir control-plane-ui lint` and `pnpm --dir control-plane-ui exec tsc --noEmit`. Describe how you tested the change in the pull request.

## Security issues

Report vulnerabilities using [SECURITY.md](SECURITY.md). Do not open a public issue for an unfixed security bug.

## Code of conduct

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
