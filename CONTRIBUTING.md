# Contributing

Thanks for helping improve the RaiCentral community edition. The project is open source under the Apache License 2.0. By submitting a contribution, you agree that your work is licensed under those terms (section 5 of the license). See [LICENSING.md](LICENSING.md).

This tree is a single-organization product. Do not add company registration, a public marketing site, an organization switcher, `X-Organization-ID`, or a second tenant key. People belong to the instance through memberships and departments. Platform roles stay separate and only authorize the admin console.

## How to contribute

All changes, from maintainers and from the community, go through GitHub pull requests against `main`. Nobody pushes to `main` directly.

1. **Start with an issue.** For a bug, open a [bug report](https://github.com/ztechnium/raicentral/issues/new?template=bug_report.yml). For a new feature or a larger change, open a [feature request](https://github.com/ztechnium/raicentral/issues/new?template=feature_request.yml) first, so we can agree on the approach before you write code. Small fixes (typos, docs, an obvious bug) can go straight to a pull request.
2. **Fork and branch.** Fork the repository and create a branch from `main` (for example `fix/approval-timeout`).
3. **Make the change** following the [coding standards](#coding-standards), with tests (see [Tests are required](#tests-are-required)).
4. **Run the checks** in [Checks before a pull request](#checks-before-a-pull-request).
5. **Open a pull request** against `main`. Fill in the template: what changed, why, how you tested it, and the linked issue (`Fixes #123`).
6. **CI and review.** CI must pass: lint, formatting, type checks, backend and frontend tests, dependency audits, secret scanning, CodeQL and container scans. A maintainer reviews every pull request and may ask for changes. Please answer review comments in the pull request thread.
7. **Merge.** A maintainer merges once CI is green and the review is approved. Your change appears under `Unreleased` in [CHANGELOG.md](CHANGELOG.md) and ships in the next release.

Issues, pull requests and review happen in English.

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

## Coding standards

CI enforces these, so a pull request that does not meet them cannot merge.

- **Python** (`src/`, `tests/`): formatted and linted with [Ruff](https://docs.astral.sh/ruff/) using the settings in `pyproject.toml` (`ruff format`, `ruff check`). Type hints on public functions; `mypy` runs on the core modules. Python 3.12+.
- **TypeScript / React** (`control-plane-ui/`): [ESLint](https://eslint.org/) with the Next.js rules, [Prettier](https://prettier.io/) formatting, and `tsc --noEmit` with strict types.
- **Database:** every schema change is a new Alembic revision; never edit a released migration.
- **API changes:** keep `/sdk/v1` backward compatible and update [docs/api/sdk-v1-openapi.yaml](docs/api/sdk-v1-openapi.yaml) when its contract changes.
- **Commit messages:** use [Conventional Commits](https://www.conventionalcommits.org/) prefixes (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `chore:`), with a short imperative summary.
- **Security:** no secrets in code or tests; fail closed when identity, policy or approval cannot be verified (see [What to change](#what-to-change)).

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
