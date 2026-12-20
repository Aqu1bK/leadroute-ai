# Product contract

> Version 1.0 · 2026-12-20 · Status: active (Phase 1)
> Companion documents: [architecture.md](architecture.md) · [Architecture decision records](adr/)

## 1. The contract in one sentence

LeadRoute AI takes an inbound lead from a web form, enriches it, scores buying intent with an LLM,
routes it by tenant-defined rules and delivers it to the tenant's CRM by webhook — within 60
seconds, with every provider cost paid by the tenant (bring your own key).

## 2. Who it is for

| User | What they want | Where they meet the product |
|---|---|---|
| Tenant admin (sales or RevOps lead at a small B2B company) | New leads researched, prioritised and assigned without manual work | Web app: routing rules, integrations, members |
| Sales rep (tenant member) | To know which leads to call first, and why | Web app: lead list and lead detail |
| Developer or agency | To integrate a form or CRM, or to self-host | REST API, webhooks, self-hosting docs |
| Maintainer (project owner) | A system that can be changed without breaking quietly | Evals, logs, audit trail |

## 3. User stories

| ID | As a … | I want … | so that … |
|---|---|---|---|
| US-01 | tenant admin | to connect a web form by pointing it at a signed webhook URL | new leads enter the pipeline automatically |
| US-02 | tenant admin | to use my own provider keys (enrichment, search, LLM) | I control cost and data access |
| US-03 | tenant admin | ordered routing rules such as "company_size > 500 → enterprise queue" | each lead reaches the right rep |
| US-04 | sales rep | to see the raw submission, enriched data with a confidence score, the intent score and the reasoning | I can decide who to contact first |
| US-05 | sales rep | lead status to update without a refresh | I react while the lead is warm |
| US-06 | tenant admin | to connect HubSpot, Zapier, Make or a custom endpoint by URL | routed leads land in my CRM |
| US-07 | tenant owner | to manage members with roles | only admins change integrations |
| US-08 | tenant admin | to see which rule fired for a lead and what was sent | I can trust and debug routing |
| US-09 | operator | to run an eval suite when the scoring prompt changes | regressions are caught before release |
| US-10 | developer | API docs and a Docker Compose setup | I can integrate or self-host without help |

## 4. Functional requirements

**Intake**

- **FR-1** `POST /api/v1/webhooks/inbound` verifies an optional HMAC signature, validates the
  payload, drops duplicates, stores the lead with status `received`, emits a `lead/received` event
  and answers `202` quickly. The endpoint never enriches inline.
- **FR-2** `GET /api/v1/leads` lists leads with filters; `GET /api/v1/leads/{id}` returns a lead
  with its raw payload.

**Enrichment**

- **FR-3** A waterfall tries Apollo, then Hunter, then AI web research (Tavily), stopping at the
  first provider that returns usable data.
- **FR-4** Each enrichment is stored with a confidence score.

**Scoring**

- **FR-5** An LLM returns `{ score, reasoning, flags }`, validated against a schema before it is
  trusted; one retry is allowed on a schema violation.
- **FR-6** Every stored score carries the prompt version and model version that produced it.
- **FR-7** Lead text is passed to the model as delimited data; suspected prompt-injection attempts
  are flagged, not obeyed.

**Routing**

- **FR-8** Each tenant maintains ordered routing rules (JSON conditions and actions). Evaluation is
  first-match-wins.
- **FR-9** The matched action is delivered by outbound webhook with retries and exponential backoff.
- **FR-10** Every evaluation writes a routing log: rule matched, payload sent, response.

**Multi-tenancy and access**

- **FR-11** Every tenant-scoped record carries `tenant_id`. Isolation is enforced by Postgres
  row-level security and by an explicit filter in the repository layer.
- **FR-12** Roles are `owner`, `admin` and `member`; configuration changes require admin.
- **FR-13** Configuration changes are written to an audit log.

**Evaluation and UI**

- **FR-14** An eval suite (hand-labelled leads) runs locally and in CI; a regression fails the run.
- **FR-15** The dashboard shows KPI cards, a lead table, lead detail, a rule builder, integrations
  and eval results, and updates lead status in near real time.

## 5. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | Webhook acknowledgement: p95 under 50 ms at the API process, excluding cold starts. |
| NFR-2 | Received → routed: p95 under 60 s. |
| NFR-3 | Enrichment succeeds for more than 85% of leads. |
| NFR-4 | Intent score correlates with hand labels at Pearson r above 0.75 on the eval set. |
| NFR-5 | Tenant-side variable cost under $0.05 per lead (depends on provider pricing). |
| NFR-6 | Every cross-tenant access attempt in the test suite is blocked. |
| NFR-7 | Every prompt-injection attempt in the test corpus is flagged. |
| NFR-8 | Processing is at-least-once with idempotent side effects; failures are visible in the lead status and logs. |
| NFR-9 | Logs are structured JSON and every state transition is traceable by lead id. |
| NFR-10 | Runs locally with Docker Compose and deploys to free hosting tiers. |
| NFR-11 | The product is not offered for credit scoring, recruitment screening or other high-risk decisions about people. |

## 6. Scope

**In scope for v1**

Inbound webhooks · three enrichment providers · LLM scoring through OpenAI-compatible endpoints ·
rule-based routing · outbound webhooks with recipes for Zapier, Make and HubSpot · dashboard ·
eval suite · self-hosting documentation.

**Out of scope for v1**

Outbound list building or prospecting at scale · email sequencing and dialers · native CRM SDKs
(recipes only) · billing or subscription management · credit, hiring or other high-risk decisions ·
mobile apps · multi-region deployment · any service-level agreement.

## 7. Success criteria

These are **targets from the build plan**. As of Phase 1 nothing is implemented and no number has
been measured. Each row says when it first becomes measurable.

| Criterion | Target | How it is measured | Measurable from |
|---|---|---|---|
| Webhook response time | p95 < 50 ms | Load test against the API | Phase 5 |
| End-to-end processing | p95 < 60 s | Timestamps across the lead's state transitions | Phase 8 |
| Enrichment success | > 85% | Share of leads with at least one provider result | Phase 6 |
| Scoring vs. human labels | Pearson r > 0.75 | Eval suite against the labelled dataset | Phase 10 |
| Cost per lead | < $0.05 | Provider credit consumption per lead | Phase 6 |
| Eval regression | CI fails on regression | Eval workflow on prompt changes | Phase 10 |
| Cross-tenant isolation | 100% blocked | Isolation test suite | Phase 3 |
| Injection defence | 100% flagged | Injection test corpus | Phase 7 |

## 8. Constraints

Facts below were checked against the vendor's own documentation on 2026-12-20. Allowances change;
re-check before relying on them.

**Budget.** The project runs on free tiers and bring-your-own-key. The platform ships no keys.

**Provider allowances and costs**

| Provider | Verified fact | Source |
|---|---|---|
| Hunter | Free plan: 50 credits per month. Email found costs 1 credit; email verified costs 0.5. | [hunter.io/pricing](https://hunter.io/pricing) |
| Tavily | Free key: 1,000 API credits per month. | [docs.tavily.com](https://docs.tavily.com/) |
| Groq | Free plan limits are per model; listed text models show 100 requests per day and 10 per minute. | [console.groq.com/docs/rate-limits](https://console.groq.com/docs/rate-limits) |
| Apollo | Company enrichment costs 1 credit; people enrichment costs 1–9 credits. The monthly free allowance was **not verified** (the build plan assumes 75). | [docs.apollo.io/docs/api-pricing](https://docs.apollo.io/docs/api-pricing) |
| Inngest | Free plan: 50,000 executions per month. A function run with five steps uses six executions. | [inngest.com/docs/durable-execution/limits](https://www.inngest.com/docs/durable-execution/limits) |

**Hosting**

| Platform | Verified fact | Source |
|---|---|---|
| Supabase | Free plan allows two projects, 500 MB database each; free projects pause after about 7 days of low activity. | [billing](https://supabase.com/docs/guides/platform/billing-on-supabase) · [pausing](https://supabase.com/docs/guides/platform/free-project-pausing) |
| Render | Free web services spin down after 15 minutes without traffic; free Postgres databases expire 30 days after creation. | [render.com/docs/free](https://render.com/docs/free) |
| Vercel | Hobby usage is limited. The commercial-use terms were **not verified** for this document; check them before offering a commercial service on Hobby. | [fair-use guidelines](https://vercel.com/docs/limits/fair-use-guidelines) |

**Team.** One maintainer. Every design choice must be operable by one person.

## 9. Assumptions and open questions

Open questions are tracked with their consequences in
[architecture.md §9](architecture.md#9-architecture-decisions). The ones that affect the product:

- **OQ-1 — identity provider. Resolved 2026-12-20.** Better Auth issues identity and the API
  verifies its JWTs ([ADR-007](adr/ADR-007-better-auth-identity-provider.md)).
- **OQ-4 — runtime versions. Resolved 2026-12-20.** The plan's pins stand (Python 3.12, Node 22),
  although Node 22 reaches end of life on 2027-04-30 and Python 3.12 receives security fixes only.
- **OQ-6 — vendor allowances.** The Apollo free allowance is unverified. If it is as small as the
  plan assumes, the demo must budget enrichment calls carefully.

## 10. Glossary

| Term | Meaning here |
|---|---|
| Lead | One inbound submission from a form or CRM. |
| Tenant | One customer organisation. All of its records share a `tenant_id`. |
| Enrichment | Data added to a lead from an external provider (company size, industry, verified email). |
| Waterfall | Trying providers in a fixed order and stopping at the first usable result. |
| Confidence | A score expressing how much to trust an enrichment result. |
| Intent score | An LLM-produced 1–100 estimate of buying intent, with reasoning. |
| Routing rule | A tenant-defined condition and action, evaluated in priority order. |
| BYOK | Bring your own key: the tenant supplies and pays for provider credentials. |
| Idempotency | Receiving the same webhook twice produces one lead. |
