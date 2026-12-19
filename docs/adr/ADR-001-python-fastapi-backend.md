# ADR-001: Python and FastAPI for the backend

- **Status**: Accepted (build plan v1.0) · 2026-12-20
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-002](ADR-002-langgraph-for-orchestration.md) · [ADR-003](ADR-003-provider-abstraction-pattern.md) · [architecture.md](../architecture.md)

## Context

The backend does four different jobs: it accepts webhooks, it calls external data and LLM providers,
it runs multi-step pipelines in the background, and it evaluates the quality of its own LLM output.
It will be maintained by one person on a zero budget.

Two forces pull in different directions. The web app is TypeScript, so a TypeScript backend would
mean one language across the repository. The AI and evaluation tooling, on the other hand, is
predominantly Python.

## Decision

Build the backend in Python 3.12 or newer with FastAPI, SQLAlchemy 2 and Alembic, and Pydantic v2
at every API boundary.

## Consequences

**Positive**

- **The AI toolchain stays in one runtime.** LangGraph, DeepEval and the Inngest Python SDK are
  all Python packages, so orchestration, evaluation and background functions share a language and a
  dependency tree with the API.
- **One process can serve requests and background functions.** Inngest's Python quickstart mounts
  the function endpoint on a FastAPI app, which matters when a free hosting tier charges per service.
- **Validation is part of the framework.** FastAPI lists Pydantic integration, automatic docs and
  async support among its core features ([features](https://fastapi.tiangolo.com/features/)).
- **Lifecycle is explicit.** FastAPI supports a `lifespan` handler written as an async context
  manager; the older `on_event` style is labelled deprecated in the same document
  ([lifespan](https://fastapi.tiangolo.com/advanced/lifespan/)).

**Negative**

- **Two languages, three toolchains.** The repository needs uv for Python, pnpm for TypeScript and
  Turborepo to run tasks across both. That is real setup cost for contributors.
- **No performance claim is made.** This decision was not based on a benchmark; none was run.
- **Cold starts are inherited from the host.** A Python process on a sleeping free-tier instance
  takes time to wake (see risk R-2 in the architecture document).

## Alternatives considered

| Alternative | Why not |
|---|---|
| Next.js route handlers as the only backend | Orchestration and evaluation would still need Python, which brings back a second service and a network hop. |
| TypeScript API plus a separate Python AI service | Clean separation, but two deployables for one maintainer on free tiers. Can be introduced later if the API needs to scale independently. |
| Another language for the API | No requirement here points to one. |

## Sources (accessed 2026-12-20)

- FastAPI features: https://fastapi.tiangolo.com/features/
- FastAPI lifespan: https://fastapi.tiangolo.com/advanced/lifespan/
- Inngest Python quickstart (FastAPI integration): https://www.inngest.com/docs/getting-started/python-quick-start

## Revisit when

- The API must scale independently of the AI workload.
- A second maintainer team is organised around TypeScript.
