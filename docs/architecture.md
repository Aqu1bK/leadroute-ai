# Architecture

> LeadRoute AI · arc42 architecture documentation · Version 1.1 · 2026-12-20
>
> Status: **design, landing phase by phase**. This document describes the intended system, names
> what is still undecided (§9), and lists in §5.2 which module arrives in which phase. Sections
> follow the [arc42 template](https://docs.arc42.org/home).

**Contents** — 1. [Introduction and goals](#1-introduction-and-goals) · 2. [Constraints](#2-constraints) ·
3. [Context and scope](#3-context-and-scope) · 4. [Solution strategy](#4-solution-strategy) ·
5. [Building block view](#5-building-block-view) · 6. [Runtime view](#6-runtime-view) ·
7. [Deployment view](#7-deployment-view) · 8. [Crosscutting concepts](#8-crosscutting-concepts) ·
9. [Architecture decisions](#9-architecture-decisions) · 10. [Quality requirements](#10-quality-requirements) ·
11. [Risks and technical debt](#11-risks-and-technical-debt) · 12. [Glossary](#12-glossary)

## 1. Introduction and goals

### 1.1 Requirements overview

The [product contract](product-contract.md) is the source of truth for scope. The requirements that
shape this architecture:

| Need | Requirement | Architectural consequence |
|---|---|---|
| Accept a webhook immediately | FR-1 | Intake does validation and storage only; everything else is asynchronous. |
| Try several data sources | FR-3, FR-4 | Providers sit behind one interface and run as a waterfall. |
| Trust an LLM number | FR-5, FR-6, FR-14 | Structured output, schema validation, versioned prompts, eval gate. |
| Let tenants define routing | FR-8 | Rules are data (JSON), not code; evaluation is first-match-wins. |
| Never leak data between tenants | FR-11 | Two independent filters: row-level security and the repository layer. |
| Operate it alone | NFR-8, NFR-9 | Retries with backoff, idempotent steps, structured logs. |

### 1.2 Quality goals

| Priority | Goal | How we know |
|---|---|---|
| 1 | **Tenant isolation** — no cross-tenant read or write on any code path | Isolation test suite passes, including deliberate misuse of the repository API |
| 2 | **Responsiveness** — acknowledge in under 50 ms (p95), route in under 60 s (p95) | Timed load test and per-lead transition timestamps |
| 3 | **Changeable AI behaviour** — a prompt change cannot ship a regression silently | Eval suite runs in CI and fails on regression |
| 4 | **Operable by one person** — failures are visible and recoverable | Every transition logged with lead id; failed steps retry |
| 5 | **Cost transparency** — every paid call is attributable to a lead | Provider calls logged with lead id and provider name |

### 1.3 Stakeholders

| Stakeholder | Interest |
|---|---|
| Tenant admins and sales reps | Fast, correct routing; explanations they can trust |
| Tenant customers (leads) | Their data is used only for the purpose they submitted it for |
| The maintainer | A system one person can run, debug and change |
| Future employers and contributors | Decisions that are written down and defensible |

## 2. Constraints

### 2.1 Technical

- **Stack is fixed by the build plan.** Versions below are the latest releases on the public
  registries on 2026-12-20. Exact pins live in `apps/api/pyproject.toml` and its lockfile.

  | Layer | Components (latest release, 2026-12-20) |
  |---|---|
  | API | Python 3.12 · FastAPI 0.168 · Pydantic 2.14 · SQLAlchemy 2.1 · Alembic 1.20 · structlog 26.1 |
  | AI | LangGraph 1.3 · OpenAI SDK 3.74 (pinned 3.74.x) · DeepEval 4.3 |
  | Jobs | Inngest Python SDK 0.5 |
  | Web | Node.js 22 · Next.js 16.5 · React 19.3 · TypeScript 7.1 · Tailwind 4.3 · TanStack Query 5 · Zod 4.6 (pinned 4.x) · Better Auth 1.7 |
  | Tooling | uv 0.14 · pnpm 12.30 · Turborepo 2.11 · pytest 9.2 (pinned 9.x) · ruff 0.17 · mypy 2.5 |
  | Data | PostgreSQL (major version open — see OQ-5) |

- **PostgreSQL row security behaves as documented**, not as we might wish: superusers and roles
  with `BYPASSRLS` always bypass it, table owners bypass it unless forced, and Supabase's
  `service_role` bypasses it ([PostgreSQL docs](https://www.postgresql.org/docs/current/ddl-rowsecurity.html),
  [Supabase docs](https://supabase.com/docs/guides/database/postgres/row-level-security)). Any
  isolation design that connects as such a role gets no protection from RLS.
- **LLM access is through OpenAI-compatible endpoints.** Groq documents `base_url` swap
  ([docs](https://console.groq.com/docs/openai)); OpenRouter exposes Chat Completions and Responses
  ([docs](https://openrouter.ai/docs/api-reference/overview)).
- **Free-tier limits** are listed in the [product contract §8](product-contract.md#8-constraints).

### 2.2 Organizational

- One maintainer, zero budget: every component must be runnable and affordable by one person.
- Work is split into build phases; each phase changes only its listed files.
- Conventional Commits on `development`; `main` only through pull requests once CI exists.

### 2.3 Conventions

- Backend layers: route → service → repository → provider.
- Pydantic at API boundaries; strict typing (mypy strict, strict TypeScript).
- One machine-readable error envelope; no silent exception handling; no `print()` in backend code.
- Every architectural decision gets an ADR in [`docs/adr/`](adr/).

## 3. Context and scope

LeadRoute AI sits between a tenant's lead sources and the tenant's CRM. It owns intake,
enrichment, scoring, routing and delivery. It does not own lead capture, the CRM, or provider data.

### 3.1 External interfaces

| Interface | Direction | Contract |
|---|---|---|
| Inbound webhook | in | `POST /api/v1/webhooks/inbound`, JSON payload, optional HMAC signature header |
| REST API | in | Lead, routing-rule, integration and eval endpoints under `/api/v1`, bearer token |
| Outbound webhook | out | JSON payload per routed lead, optional HMAC signature, retries with backoff |
| Apollo, Hunter, Tavily | out | HTTPS APIs using tenant-supplied keys |
| LLM providers | out | OpenAI-compatible chat or responses API using tenant-supplied keys |
| PostgreSQL | both | The system of record |
| Inngest | both | Events out; function invocations in |

### 3.2 System context

```mermaid
flowchart LR
    subgraph LR["LeadRoute AI"]
        Web["Web app (Next.js)"]
        API["API (FastAPI)"]
        Fn["Background functions (Inngest + LangGraph)"]
    end
    Src["Lead source (web form, CRM)"] -->|"inbound webhook"| API
    Usr["Tenant users"] -->|"HTTPS"| Web
    Web -->|"REST / JSON"| API
    API -->|"events"| Ing["Inngest"]
    Ing -->|"invokes"| Fn
    API --> DB[("PostgreSQL")]
    Fn --> DB
    Fn -->|"company and contact data"| Ap["Apollo"]
    Fn -->|"email verification"| Hu["Hunter"]
    Fn -->|"AI web research"| Ta["Tavily"]
    Fn -->|"structured output"| LLM["LLM providers (OpenRouter, Groq, OpenAI)"]
    Fn -->|"outbound webhook"| CRM["Tenant CRM (HubSpot, Zapier, custom)"]
```

ASCII fallback:

```
  Lead source ──webhook──▶ ┌──────────────────────────────┐
  Tenant users ──HTTPS──▶  │        LeadRoute AI          │
                           │  Web app ─▶ API ─▶ Functions │
                           │      │        │       │      │
                           └──────┼────────┼───────┼──────┘
                                  ▼        ▼       ▼
                              PostgreSQL  Inngest  Apollo / Hunter / Tavily
                                                    LLM providers
                                                    Tenant CRM ◀──webhook──┘
```

## 4. Solution strategy

Eight decisions carry the rest of the design.

1. **Accept fast, process later.** The intake endpoint validates, stores and emits an event, then
   returns `202`. No network call to a provider happens on the request path.
2. **The pipeline is three independent background functions** — enrich, score, route — chained by
   events. Each can fail and retry without replaying the others.
3. **Graphs wrap pure functions.** LangGraph expresses order and fallbacks; the actual logic lives
   in plain, typed functions that are tested without a graph or a network (ADR-002).
4. **One LLM interface for several vendors.** The OpenAI-compatible API is the common contract;
   providers differ by base URL, key and model id (ADR-003).
5. **Isolation in depth.** Row-level security as the backstop, an explicit tenant filter in the
   repository layer as the primary guard (ADR-004).
6. **Raw payload as `jsonb`, typed columns for what matters.** Source forms vary; rules need
   reliable fields (ADR-006).
7. **Every score is versioned, and prompt changes are gated.** `prompt_version` and
   `model_version` travel with each score; the eval suite decides whether a change may merge (ADR-005).
8. **One error envelope, structured logs everywhere.** Handlers translate exceptions into a
   standard body; services log with bound context (lead id, tenant id).

One identity decision sits under all of them: Better Auth is the identity provider and the API
verifies the JWTs its JWT plugin issues (ADR-007).

## 5. Building block view

### 5.1 Containers

```mermaid
flowchart TD
    Web["Web app (Next.js 16)"] --> Api["API (FastAPI)"]
    Api --> Svc["Services (business logic)"]
    Svc --> Repo["Repositories (data access, tenant filter)"]
    Repo --> DB[("PostgreSQL with RLS")]
    Svc --> Aud["Audit trail"]
    Fn["Background functions (Inngest)"] --> Gr["Agents (LangGraph)"]
    Gr --> Core["Pure core functions (enrich, score, route)"]
    Core --> EP["Enrichment providers"]
    Core --> LP["LLM providers"]
    Core --> Repo
    Core --> Out["Outbound webhook sender"]
```

ASCII fallback:

```
 Web app ─▶ API ─▶ Services ─▶ Repositories ─▶ PostgreSQL (RLS)
                │        │
                │        └─▶ Audit trail
 Functions ─▶ Agents (LangGraph) ─▶ Pure core functions ─┬─▶ Enrichment providers
                                                          ├─▶ LLM providers
                                                          ├─▶ Repositories
                                                          └─▶ Outbound webhook sender
```

### 5.2 Planned modules

Each module below arrives in the phase listed.

| Area | Planned location | Phase |
|---|---|---|
| API routes | `apps/api/app/api/v1/endpoints/` (webhooks, leads, pipelines, integrations, evals, health) | 2, 5, 8, 9, 10 |
| Application, config, errors, logging | `apps/api/app/` (`main.py`, `config.py`, `errors.py`, `logging_config.py`) | 2 |
| Auth and roles | `apps/api/app/auth/` | 4 |
| Data models and session | `apps/api/app/db/` | 3 |
| Agents | `apps/api/app/agents/` (enrichment, scoring, routing) | 6, 7, 8 |
| Providers | `apps/api/app/providers/llm/`, `apps/api/app/providers/enrichment/` | 6, 7 |
| Services | `apps/api/app/services/` | 3–9 |
| Background functions | `apps/api/app/workers/` | 5, 6, 7, 8 |
| Security helpers | `apps/api/app/security/` (tenant isolation, injection defence) | 3, 7 |
| Eval harness | `apps/api/app/eval/`, `packages/eval-suite/` | 10 |
| Web app | `apps/web/` | 11 |

## 6. Runtime view

### 6.1 A lead travels through the system

```mermaid
sequenceDiagram
    autonumber
    participant Src as Lead source
    participant Api as API
    participant DB as PostgreSQL
    participant Ing as Inngest
    participant Fn as Functions
    participant Ext as Providers and CRM
    Src->>Api: POST /api/v1/webhooks/inbound
    Api->>Api: verify signature, validate, check duplicate
    Api->>DB: insert lead (status = received)
    Api->>Ing: send event lead/received
    Api-->>Src: 202 Accepted
    Ing->>Fn: enrich_lead
    Fn->>Ext: Apollo, then Hunter, then AI research
    Fn->>DB: insert enrichment and confidence
    Ing->>Fn: score_lead
    Fn->>Ext: LLM structured output
    Fn->>DB: insert score, prompt_version, model_version
    Ing->>Fn: route_lead
    Fn->>DB: load rules, find first match
    Fn->>Ext: POST outbound webhook (retry with backoff)
    Fn->>DB: insert routing log
```

The same flow in ASCII:

```
 Source   API        DB         Inngest    Functions   Providers / CRM
   │ POST webhook  │             │           │             │
   ├──────────────▶│ verify      │           │             │
   │               ├─insert────▶│           │             │
   │               ├─event────────────────▶│             │
   │◀────202───────┤             │           │             │
   │               │             │ enrich ─▶│──lookup────▶│
   │               │             ├─store────│             │
   │               │             │ score ──▶│──LLM call──▶│
   │               │             ├─store────│             │
   │               │             │ route ──▶│──webhook───▶│
   │               │             └─log──────│             │
```

### 6.2 Enrichment waterfall

```mermaid
stateDiagram-v2
    [*] --> TryApollo
    TryApollo --> Done: usable data
    TryApollo --> TryHunter: error or nothing usable
    TryHunter --> Done: usable data
    TryHunter --> TryResearch: error or nothing usable
    TryResearch --> Done: usable data
    TryResearch --> Exhausted: error or nothing usable
    Done --> [*]
    Exhausted --> [*]
```

```
 start ─▶ Apollo ─ok─▶ done
            │fail
            ▼
          Hunter ─ok─▶ done
            │fail
            ▼
        AI research ─ok─▶ done
            │fail
            ▼
        exhausted (lead marked, never silently dropped)
```

### 6.3 Lead lifecycle

Status names are a proposal; the build plan fixes only `received`, `enriched` and `scored`.

```mermaid
stateDiagram-v2
    [*] --> received: webhook accepted
    received --> enriched: enrichment stored
    received --> enrichment_failed: every provider failed
    enriched --> scored: score stored
    enriched --> scoring_failed: LLM disabled or timed out
    scored --> routed: rule matched, webhook delivered
    scored --> unrouted: no rule matched
    routed --> [*]
    unrouted --> [*]
```

```
 received ─▶ enriched ─▶ scored ─▶ routed
     │            │          └──▶ unrouted (no rule matched)
     │            └──▶ scoring_failed
     └──▶ enrichment_failed
```

### 6.4 Failure scenarios

| Scenario | What happens | What the caller sees |
|---|---|---|
| Invalid signature | Request rejected before any write | Error envelope, `UNAUTHORIZED` |
| Payload fails validation | No write | Error envelope, `VALIDATION_ERROR` |
| Duplicate webhook | Existing lead returned, no second event | `202`; no duplicate row |
| All enrichment providers fail | Lead marked `enrichment_failed`; error logged with lead id | Visible in dashboard and logs |
| LLM output violates the schema | One retry; then `scoring_failed` | Logged with the raw output length, not its content |
| No rule matches | Lead marked `unrouted` | Routing log records the evaluation |
| Outbound webhook fails | Retries with exponential backoff; then logged as failed | Routing log holds attempts and last response |
| Request names another tenant's lead | Repository filter and RLS both return nothing | `NOT_FOUND` (not `FORBIDDEN`, to avoid confirming existence) |

## 7. Deployment view

### 7.1 Local development

Docker Compose starts PostgreSQL. The API (which also serves the Inngest endpoint — the Inngest
Python quickstart mounts it on a FastAPI app) and the Next.js dev server run on the host with uv
and pnpm. Inngest's dev server runs locally.

### 7.2 Production (free tiers)

```mermaid
flowchart LR
    B["Browser"] --> V["Vercel — web app"]
    V --> R["Render — API + Inngest functions"]
    R --> S["Supabase — PostgreSQL"]
    I["Inngest Cloud"] -->|"invokes functions"| R
    R --> E["Enrichment and LLM providers"]
    R --> C["Tenant CRM"]
```

```
 Browser ─▶ Vercel (web) ─▶ Render (API + functions) ─▶ Supabase (PostgreSQL)
                                 ▲        │        │
                 Inngest Cloud ──┘        │        └─▶ Tenant CRM
                                           └─▶ providers
```

| Component | Host | Verified limitation (2026-12-20) |
|---|---|---|
| Web app | Vercel Hobby | Usage-limited; commercial-use terms not verified for this document |
| API and functions | Render free web service | Spins down after 15 minutes without traffic ([docs](https://render.com/docs/free)) |
| Database | Supabase free project | Pauses after about 7 days of low activity ([docs](https://supabase.com/docs/guides/platform/free-project-pausing)) |
| Job orchestration | Inngest free plan | 50,000 executions per month; a run with *n* steps uses *n + 1* ([docs](https://www.inngest.com/docs/durable-execution/limits)) |

Where the Inngest functions run in production is open (OQ-2).

## 8. Crosscutting concepts

### 8.1 Multi-tenancy

- Every tenant-scoped table carries `tenant_id`; composite indexes lead with it.
- **Primary guard:** repositories accept a tenant context and add `tenant_id` to every statement.
  No service calls the database without one.
- **Backstop:** row-level security policies compare `tenant_id` with a per-transaction setting
  (`SET LOCAL app.current_tenant`). This only protects anything if the application's database role
  is subject to RLS — a `BYPASSRLS` or owner role silently disables it. The migration phase must
  create a dedicated role and prove it with a cross-tenant test.
- The tenant context comes from the validated Better Auth token (ADR-007), never from request body
  fields.

### 8.2 Security

- Inbound webhooks: optional HMAC signature; required in production for tenants that enable it.
- API access: a Better Auth JWT is validated on every request (ADR-007); the role is checked by a
  dependency.
- Prompt injection: lead text is passed as delimited data inside a fixed instruction; output must
  match a schema; attempts are flagged.
- Secrets: environment variables only, documented in `.env.example`, never committed.
- Data minimisation: raw payloads may contain personal data; a retention policy is still to be
  written (risk R-6).

### 8.3 Error handling and logging

- Exceptions become one envelope: `code`, `message`, `details`. Codes are a fixed list
  (`UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `VALIDATION_ERROR`, `RATE_LIMITED`, `LLM_TIMEOUT`,
  `EXTRACTION_FAILED`, …).
- Logs are structured (console locally, JSON when hosted) and carry `tenant_id`, `lead_id`,
  `function` and `event` where relevant.
- No step fails silently: each terminal failure sets a lead status and writes a log entry.

### 8.4 Configuration and secrets

A single pydantic-settings `Settings` class reads the environment (Phase 2). `.env.example` is its
human-readable contract.

### 8.5 Evaluation

Scores are reproducible: each one stores `prompt_version` and `model_version`. The eval suite runs
the scoring function over a hand-labelled dataset and reports correlation with the labels and the
difference from a stored baseline. A regression fails CI.

### 8.6 Idempotency

Webhook intake deduplicates on an idempotency key. Background steps write with unique constraints
per lead and step, so a retry cannot create a second enrichment or score.

## 9. Architecture decisions

| ID | Decision | Record | Status |
|---|---|---|---|
| ADR-001 | Python and FastAPI for the backend | [ADR-001](adr/ADR-001-python-fastapi-backend.md) | Accepted (build plan v1.0) |
| ADR-002 | LangGraph for orchestration | [ADR-002](adr/ADR-002-langgraph-for-orchestration.md) | Accepted (build plan v1.0) |
| ADR-003 | Provider abstraction through OpenAI-compatible endpoints | [ADR-003](adr/ADR-003-provider-abstraction-pattern.md) | Accepted (build plan v1.0) |
| ADR-004 | Row-level security as backstop, repository filter as primary guard | [ADR-004](adr/ADR-004-rls-tenant-isolation.md) | Accepted (build plan v1.0); amended 2026-12-20 |
| ADR-005 | DeepEval eval harness in CI | [ADR-005](adr/ADR-005-deepeval-for-ci.md) | Accepted (build plan v1.0) |
| ADR-006 | `jsonb` for raw lead payloads | [ADR-006](adr/ADR-006-postgres-jsonb-for-flexible-payloads.md) | Accepted (build plan v1.0) |
| ADR-007 | Better Auth as the identity provider, verified through its JWT plugin | [ADR-007](adr/ADR-007-better-auth-identity-provider.md) | Accepted (2026-12-20) |

### Open questions

Each needs a decision before the phase named. When one is decided, it is recorded as an ADR, as
OQ-1 was.

| ID | Question | Why it matters | Recommendation | Decide by | Status |
|---|---|---|---|---|---|
| OQ-1 | Which system issues the identity the API trusts: Better Auth or Supabase Auth? | The plan used Better Auth in the web app but specified "Supabase JWT validation" in the API. Better Auth issues its own sessions and documents a migration path *away* from Supabase Auth ([docs](https://better-auth.com/docs/llms.txt)), so the two could not both be right. | Better Auth as the identity provider, its organization plugin for tenants, and its JWT or bearer plugin for the API ([JWT](https://better-auth.com/docs/plugins/jwt), [bearer](https://better-auth.com/docs/plugins/bearer)). | Phase 4 | **Resolved 2026-12-20** — Better Auth with its JWT plugin; [ADR-007](adr/ADR-007-better-auth-identity-provider.md) |
| OQ-2 | Where do Inngest functions run in production? | Inngest's Python quickstart serves functions from the FastAPI app. On Render's free tier that process sleeps after 15 idle minutes, so the first job after a pause pays a cold start against the 60-second target. | Keep one process for now; measure cold-start latency before Phase 12 and decide between a paid instance, a keep-alive, or accepting the delay for the demo. | Phase 12 | Open |
| OQ-3 | Does the Bedrock provider belong in the first release? | The plan lists `bedrock_provider.py`, but the base-URL pattern of ADR-003 assumes an OpenAI-compatible endpoint. Whether Bedrock offers one was not verified. | Leave it out until asked for; ADR-003 covers OpenAI-compatible providers only. | Phase 7 | Open |
| OQ-4 | Node 22 or newer? Python 3.12 or newer? | Node 22 reaches end of life on 2027-04-30 ([schedule](https://github.com/nodejs/Release)); Python 3.12 receives security fixes only ([status](https://devguide.python.org/versions/)). | Keep the plan's pins; floors stay `>=22.12.0` and `>=3.12`. | Phase 2 | **Resolved 2026-12-20** — the pins stand: Python 3.12, Node 22 |
| OQ-5 | Which PostgreSQL major version? | The plan says 16; PostgreSQL 19 is current upstream ([versioning](https://www.postgresql.org/support/versioning/)). Supabase's default was not verified. | Use whatever the Supabase project provides; pin it in the Compose file to match. | Phase 3 | Open |
| OQ-6 | What is Apollo's free monthly allowance? | The plan assumes 75 credits. Company enrichment costs 1 credit and people enrichment 1–9 ([docs](https://docs.apollo.io/docs/api-pricing)); a small allowance limits the demo. | Confirm in the account before Phase 6 and budget calls per lead. | Phase 6 | Open |
| OQ-7 | Where is `pnpm-workspace.yaml`? | pnpm reads workspace members only from that file ([docs](https://pnpm.io/workspaces)); it is missing from the plan's tree. | Add it when the web package is created. | Phase 11 | Open |
| OQ-8 | Which OpenAI SDK major? | The plan said 1.x; the registry is at 3.74. Its API surface was not reviewed. | Re-verify the structured-output calls at Phase 7. | Phase 7 | **Resolved 2026-12-20** — pinned 3.74.x; the structured-output calls are still re-verified at Phase 7 |
| OQ-9 | Which Zod major? | The plan said v3; the registry is at 4.6. | Decide when the web package is created. | Phase 11 | **Resolved 2026-12-20** — pinned 4.x |

## 10. Quality requirements

| Scenario | Metric | Target |
|---|---|---|
| A form submits a lead | Time from request received to `202` sent | p95 < 50 ms |
| A lead is accepted | Time from `received` to `routed` | p95 < 60 s |
| A repository is called with a mismatched tenant context | Rows visible | 0 |
| A connection with a non-RLS role is used by mistake | Detected by | Startup check or test that fails |
| A prompt change lowers scoring quality | Detected by | Eval CI job fails |
| A provider is down for 10 minutes | Outcome | Leads retried; none lost; failures visible |
| A new maintainer reads the repository | Time to find where a request is handled | Under 10 minutes with this document |

## 11. Risks and technical debt

| ID | Risk | Impact | Mitigation |
|---|---|---|---|
| R-1 | Two identity systems in the plan (OQ-1) | Auth built twice or insecurely | **Resolved 2026-12-20** — one provider chosen in [ADR-007](adr/ADR-007-better-auth-identity-provider.md) |
| R-2 | Free-tier sleep and pause cycles | Demo latency spikes; 50 ms and 60 s targets unreachable after idle | Measure; state measured numbers, not targets, in the README |
| R-3 | Small vendor allowances | Demo exhausts credits | Cache enrichment; budget calls per lead (OQ-6) |
| R-4 | LLM scoring is probabilistic | Confident but wrong scores | Eval gate before any quality claim (ADR-005) |
| R-5 | Dependencies moved since the plan was written (OpenAI SDK, pytest, Zod) | Examples and patterns in the plan are outdated | Re-verify every API surface in its phase; majors decided 2026-12-20 |
| R-6 | Raw payloads hold personal data | Privacy exposure | Retention policy and access rules before real data (§8.2) |
| R-7 | The "only open-source engine" positioning is unverified | Credibility if challenged | Phrase as a thesis until a survey supports it |
| R-8 | One maintainer | Slow fixes, bus factor of one | Documentation, ADRs, simple operations |
| R-9 | Node 22 end of life on 2027-04-30 | Unsupported runtime | Raise the floor to 24 when convenient (OQ-4) |

## 12. Glossary

| Term | Meaning |
|---|---|
| Tenant | One customer organisation; all of its records share a `tenant_id` |
| RLS | Row-level security: PostgreSQL filters rows by policy per role and setting |
| Waterfall | Providers tried in a fixed order until one returns usable data |
| Durable function | A background function whose steps are recorded so a retry resumes where it stopped |
| Execution (Inngest) | One function run or one step; a run with *n* steps uses *n + 1* executions |
| BYOK | Bring your own key; the tenant pays the provider |
| ADR | Architecture decision record |
| Eval gate | A CI check that fails when scoring quality drops against a baseline |
