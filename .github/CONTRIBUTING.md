# Contributing to LeadRoute AI

LeadRoute AI has an API skeleton under `apps/api` and a CI workflow; the database, authentication
and web app arrive in later phases. The most useful contributions right now are documentation
fixes, decision feedback and tooling.

## Ways to contribute

- **Report a problem** — open an issue with the page or command involved, what you expected, and what happened.
- **Challenge a decision** — comment on the relevant record in `docs/adr/`. Decisions are meant to be argued with.
- **Send a pull request** — keep it to one concern.

## Development setup

| Tool | Version | Notes |
|---|---|---|
| Node.js | 22.12 or newer | LTS lines 22, 24 and 26 are supported upstream as of December 2026. |
| pnpm | 12.x | `npm install -g pnpm` (pnpm's docs recommend npm on Windows). The exact version is declared in `package.json`. |
| Python | 3.12 | Pinned in `.python-version`; uv installs it when it is missing. |
| uv | 0.14.x | Manages the Python interpreter, the dependencies and the workspace. CI pins 0.14.0. |
| GNU make | optional | Each `Makefile` target is one command you can run directly. |

Clone the repository (or your fork), then from its root:

```bash
pnpm install   # installs Turborepo
uv sync        # installs Python 3.12 and the API's dependencies from the lockfile
make help      # lists the targets
```

## Branching and commits

- `development` is the working branch: branch from it and merge back into it.
- `main` receives changes only through pull requests that pass the CI check.
- Commit messages follow [Conventional Commits](COMMIT_CONVENTION.md).

## Pull requests

The [pull request template](PULL_REQUEST_TEMPLATE.md) lists the checks. Two matter most:

- Run every check that exists for the area you touched, before you push: `make check` runs
  every API gate in CI's order. Without make, run the commands it lists — and note that
  `make typecheck` is the one to use for types, not a bare `mypy`: it always checks against
  a fresh cache, because a warm local cache can report success that CI's cold run
  contradicts (`scripts/typecheck_cold.py`). CI runs the API checks on every pull request.
- Never commit secrets. `.env` files are ignored; `.env.example` documents the variables. CI fails
  if any other `.env` file is tracked.

## Code standards

- **Backend layout**: route → service → repository → provider. Handlers stay thin; business logic lives in services.
- **Types**: Python is fully typed and checked with `mypy` in strict mode; the web app uses strict TypeScript.
- **Validation**: Pydantic at API boundaries, Zod at web boundaries.
- **Tests**: important behaviour gets a happy path, an invalid input and a failure case.
- **Errors**: machine-readable codes from one standard envelope; no silent exception handling; no `print()` in backend code.
- **Decisions**: a change to an architectural decision updates the ADR in `docs/adr/` or adds a new one.
