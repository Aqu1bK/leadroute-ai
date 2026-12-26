# LeadRoute AI

**Inbound lead enrichment, AI intent scoring and rule-based CRM routing — open source, self-hostable, bring your own keys.**

> **Status: foundation (Phase 1).** This repository currently contains the product contract, the
> architecture documentation, seven architecture decision records and the toolchain configuration.
> There is no application code yet. The [roadmap](#roadmap) says what comes next, and nothing on
> this page is a measured result unless it says so.

## The 30-second version

A lead fills in a form. Within about a minute, without anyone researching by hand, LeadRoute AI
has looked the lead's company up across data providers, asked an LLM how likely this lead is to
buy and why, matched the lead against the customer's own routing rules, and delivered it to the
right place in the customer's CRM.

```mermaid
flowchart LR
    A["Lead submits a form"] --> B["Webhook received<br/>validated, deduplicated"]
    B --> C["Enriched<br/>Apollo → Hunter → AI research"]
    C --> D["Scored<br/>LLM intent score with reasoning"]
    D --> E["Routed<br/>first matching rule wins"]
    E --> F["Delivered to the CRM<br/>by webhook"]
```

Each tenant brings their own provider keys, so the software costs nothing to run beyond the
provider calls a tenant chooses to make. The same software runs locally with Docker Compose.

**Positioning, stated honestly.** Our working thesis is that no open-source project unifies these
three steps — enrichment, AI intent scoring and rule-based routing — for *inbound* leads. That is a
thesis, not a survey result; open-source tools exist for parts of it.

## How it works

1. **Intake.** `POST /api/v1/webhooks/inbound` verifies an optional HMAC signature, validates the
   payload, drops duplicates, stores the lead and acknowledges with `202`. No external call happens
   on the request path.
2. **Enrichment.** A background function tries Apollo, then Hunter, then AI web research, and
   stores the first usable result with a confidence score.
3. **Scoring.** An LLM returns a score, a reasoning and flags. The output must match a schema, and
   every score records the prompt and model version that produced it.
4. **Routing.** The lead is matched against the tenant's ordered rules; the first match decides the
   destination, which receives a signed webhook with retries.
5. **Visibility.** A dashboard shows each lead, its enrichment, its score and reasoning, and which
   rule fired.
6. **Evaluation.** A labelled dataset and an eval suite gate changes to the scoring prompt.

## Tech stack

Versions are the latest releases on the public registries on 2026-12-20. They are **not pinned
yet**; each is pinned in the build phase that first installs it.

| Layer | Technology |
|---|---|
| API | Python 3.12+ · FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · structlog |
| AI | LangGraph · OpenAI SDK pointed at OpenAI-compatible endpoints (OpenAI, Groq, OpenRouter) · DeepEval |
| Background jobs | Inngest (Python SDK) |
| Web | Next.js (App Router) · React · TypeScript · Tailwind CSS · TanStack Query · Zod · Better Auth |
| Data | PostgreSQL (JSONB, row-level security) via Supabase |
| Tooling | uv · pnpm · Turborepo · pytest · ruff · mypy · Docker Compose · GitHub Actions |

## Repository layout

```
.
├── apps/
│   ├── api/            # FastAPI backend            (from Phase 2)
│   └── web/            # Next.js dashboard          (from Phase 11)
├── packages/
│   └── eval-suite/     # Labelled dataset + evals   (from Phase 10)
├── docs/
│   ├── product-contract.md
│   ├── architecture.md
│   └── adr/            # Architecture decision records
├── .github/            # Contributing guide, PR template, commit convention
├── Makefile            # Common commands
├── pyproject.toml      # Python workspace root (uv)
├── package.json        # JavaScript workspace root (pnpm, Turborepo)
└── turbo.json          # Task definitions
```

## Getting started

| Tool | Version | Install |
|---|---|---|
| Node.js | 22.12 or newer | [nodejs.org](https://nodejs.org/en/download) |
| pnpm | 12.x | `npm install -g pnpm` ([docs](https://pnpm.io/installation)) |
| Python | 3.12 or newer | [python.org](https://www.python.org/downloads/) |
| uv | 0.14.x | [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/) |

```bash
pnpm install   # installs Turborepo
uv sync        # installs Python 3.12 and the API's dependencies from the lockfile
```

### Run the checks

The API has four gates, and CI runs all of them on every push. Run them from the
repository root before you push:

```bash
cd apps/api
uv run --locked ruff check . && uv run --locked ruff check ../../scripts   # lint
uv run --locked ruff format --check .                                     # formatting
cd ../.. && uv run --locked --directory apps/api python ../../scripts/typecheck_cold.py  # types
cd apps/api && uv run --locked pytest                                     # tests
```

Always type-check through `scripts/typecheck_cold.py`, not a bare `mypy`: it checks
against a fresh cache every time, because a warm local cache can report success that
CI contradicts. CI calls the same script.

With [GNU make](https://www.gnu.org/software/make/) installed, `make check` runs the
same four gates in the same order.

### What exists today

A FastAPI API (`apps/api`): tenant-isolated PostgreSQL with row-level security, Better
Auth JWT verification, signed webhook intake, a provider waterfall for enrichment, and
LLM intent scoring — each covered by tests. It does not run end to end yet: it needs
Postgres, an Inngest dev server and an LLM endpoint, and the dashboard is not built.

## Roadmap

| Phase | Scope | State |
|---|---|---|
| 1 | Product contract, architecture, ADRs, toolchain | **done** |
| 2 | API skeleton: config, logging, error envelope, health check | next |
| 2.5 | CI gate | planned |
| 3 | Database schema, migrations, row-level security, seed data | planned |
| 4 | Authentication and roles | planned (Better Auth, see ADR-007) |
| 5 | Webhook intake and lead storage | planned |
| 6 | Waterfall enrichment | planned |
| 7 | LLM intent scoring | planned |
| 8 | Rule-based routing engine | planned |
| 9 | CRM webhook delivery | planned |
| 10 | Eval suite in CI | planned |
| 11 | Dashboard | planned |
| 12 | Deployment | planned |
| 13 | Testing, docs, interview pack | planned |

## Success criteria

These are **targets**, not results. Nothing has been measured yet.

| Criterion | Target |
|---|---|
| Webhook acknowledgement | p95 under 50 ms |
| Received to routed | p95 under 60 s |
| Enrichment success | above 85% of leads |
| Scoring vs. human labels | Pearson r above 0.75 |
| Cross-tenant isolation | 100% of attempts blocked |
| Prompt-injection attempts | 100% flagged |

## Documentation

- [Product contract](docs/product-contract.md) — users, requirements, scope, constraints
- [Architecture](docs/architecture.md) — context, containers, runtime views, open questions, risks
- [Architecture decision records](docs/adr) — seven decisions with alternatives and sources

## Contributing and license

Read [CONTRIBUTING.md](.github/CONTRIBUTING.md). Commits follow
[Conventional Commits](.github/COMMIT_CONVENTION.md).

[MIT](LICENSE) © 2026 Mohd Aquib Khan
