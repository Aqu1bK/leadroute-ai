# Contributing to LeadRoute AI

LeadRoute AI is in its foundation phase (documentation and repository scaffolding), so the most
useful contributions right now are documentation fixes, decision feedback and tooling.

## Ways to contribute

- **Report a problem** — open an issue with the page or command involved, what you expected, and what happened.
- **Challenge a decision** — comment on the relevant record in `docs/adr/`. Decisions are meant to be argued with.
- **Send a pull request** — keep it to one concern.

## Development setup

| Tool | Version | Notes |
|---|---|---|
| Node.js | 22.12 or newer | LTS lines 22, 24 and 26 are supported upstream as of December 2026. |
| pnpm | 12.x | `npm install -g pnpm` (pnpm's docs recommend npm on Windows). |
| Python | 3.12 or newer | 3.12 receives security fixes only; 3.14 is a safer daily driver. |
| uv | 0.14.x | Manages Python dependencies and the workspace. |
| GNU make | optional | Each `Makefile` target delegates to a `pnpm` script you can run directly. |

Clone the repository (or your fork), then from its root:

```bash
pnpm install   # installs Turborepo; Python tooling arrives with the API package
make help
```

## Branching and commits

- `development` is the working branch: branch from it and merge back into it.
- `main` receives changes only through pull requests, once CI checks are in place.
- Commit messages follow [Conventional Commits](COMMIT_CONVENTION.md).

## Pull requests

The [pull request template](PULL_REQUEST_TEMPLATE.md) lists the checks. Two matter most:

- Run every check that exists for the area you touched (`make help`).
- Never commit secrets. `.env` files are ignored; `.env.example` documents the variables.

## Code standards

- **Backend layout**: route → service → repository → provider. Handlers stay thin; business logic lives in services.
- **Types**: Python is fully typed and checked with `mypy` in strict mode; the web app uses strict TypeScript.
- **Validation**: Pydantic at API boundaries, Zod at web boundaries.
- **Tests**: important behaviour gets a happy path, an invalid input and a failure case.
- **Errors**: machine-readable codes from one standard envelope; no silent exception handling; no `print()` in backend code.
- **Decisions**: a change to an architectural decision updates the ADR in `docs/adr/` or adds a new one.
