# ADR-009: Inngest event delivery after the response, with the durability gap recorded

- **Status**: Accepted · 2026-12-21
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-004](ADR-004-rls-tenant-isolation.md) (tenant binding) · build plan Phase 5 (FR-1) · Phase 6/12 re-drive item (see PROGRESS)

## Context

FR-1 requires the intake endpoint to store the lead, emit a `lead/received` event and
answer `202` "quickly" (the plan's bar: under 50 ms), and to never enrich inline. Inngest
is the plan-mandated durable-execution queue: the enrichment function is triggered by the
`lead/received` event. The open question was *when* the API sends that event relative to
the response.

Constraint: decision D-3 keeps database-touching routes synchronous (`def`), so they run
in FastAPI's threadpool — while `Inngest.send` is a coroutine. An `async` intake route
would put the event loop in charge of blocking database calls, which D-3 exists to
prevent.

## Decision

The 202 is written first; the event send runs as a FastAPI **background task** after the
response (`app/workers/inngest.py`, decision PM-4). The task is async, so the coroutine
runs naturally; every failure is logged with the lead id and never turns the answered
request into a 500.

## Consequences

**Positive**

- The response path is one insert and one commit; the event send cannot add latency.
- A down Inngest dev server degrades to a log line, not a failed intake.
- The send is retried by Inngest itself once delivered — the function side keeps
  Inngest's durability guarantees.

**Negative — the durability gap, recorded deliberately**

- **A crash between the 202 and the send loses the event.** The lead is stored; no
  enrichment ever triggers. This is the accepted cost of fire-after-response, and the
  reason a Phase 6/12 item exists: a **re-drive mechanism** (an outbox table written in
  the intake transaction with a sweeper, or reconciliation of "received" leads with no
  downstream enrichment rows). Not built now, by decision.
- The event is at-least-once only after delivery; consumers must stay idempotent on
  `lead_id` — the intake dedup index is the model for that.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| `await client.send(...)` inside an async intake route | Violates D-3: blocking database calls on the event loop. |
| `asyncio.run()` inside the sync route | A fresh event loop per request, and the send latency lands inside the 50 ms budget. |
| Transactional outbox, now | The correct durable answer, but it needs a sweeper process and a second table; the Phase 6/12 item carries it. |

## Sources (accessed 2026-12-21)

- Inngest Python SDK reference: https://www.inngest.com/docs/reference/python
- Inngest SDK overview: https://www.inngest.com/docs/sdk/overview
- API verified against the installed `inngest` 0.5.21 source: `Inngest.__init__`,
  `send`, `fast_api.serve`, `create_function`, `Event`, `ContextSync`.

## Revisit when

- The Phase 6/12 re-drive item is scheduled (the gap stops being acceptable once real
  enrichment providers cost money per lost event).
- An event must be delivered transactionally with the insert (the outbox answers it).
