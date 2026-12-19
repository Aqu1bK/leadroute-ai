# ADR-003: Provider abstraction through OpenAI-compatible endpoints

- **Status**: Accepted (build plan v1.0) · 2026-12-20
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-001](ADR-001-python-fastapi-backend.md) · [architecture.md §9](../architecture.md#9-architecture-decisions) (OQ-3, OQ-8)

## Context

Tenants bring their own LLM keys. The product must work with at least OpenAI, Groq and OpenRouter,
must let a tenant switch provider by configuration, and must not be written around one vendor's
quirks. The build plan lists a `bedrock_provider.py` as well.

## Decision

Define one `LLMProvider` interface. Each concrete provider configures an OpenAI SDK client with its
own `base_url`, API key and default model. Scoring code depends on the interface only.

The pattern rests on documented behaviour:

- The OpenAI Python SDK accepts a `base_url` argument and an `OPENAI_BASE_URL` environment variable
  ([README](https://github.com/openai/openai-python)).
- Groq states its API is "mostly compatible with OpenAI's client libraries" and documents
  `base_url="https://api.groq.com/openai/v1"` ([docs](https://console.groq.com/docs/openai)).
- OpenRouter serves both the Responses API and the Chat Completions API under `/api/v1`
  ([docs](https://openrouter.ai/docs/api-reference/overview)).

## Consequences

**Positive**

- **One client, several vendors.** A new OpenAI-compatible provider is a configuration entry, not
  a new integration.
- **Failures are isolated.** Timeouts, rate limits and malformed output are raised behind one
  interface, so the scoring pipeline handles them in one place.
- **No framework lock-in for model calls.** The dependency is the vendor's own SDK.

**Negative**

- **"Mostly compatible" is not identical.** Providers differ in structured-output support, rate-limit
  headers and error shapes. Each provider needs a small contract test.
- **Not every provider fits.** Whether Amazon Bedrock exposes an OpenAI-compatible endpoint was not
  verified. It is left out of the first release (OQ-3).
- **The SDK moved on.** The build plan says the OpenAI SDK is "1.x"; the registry is at 3.74. The
  structured-output calls must be re-verified when scoring is built (OQ-8).

## Alternatives considered

| Alternative | Why not |
|---|---|
| A separate SDK per provider | More code, more failure modes, and every provider change touches the scoring pipeline. |
| A model-abstraction layer from an agent framework | Adds a dependency whose behaviour this project does not control. Not evaluated in detail this phase. |
| A routing gateway service | Another deployable and another point of failure for one maintainer. Tenants can already point a provider at such a gateway themselves. |

## Sources (accessed 2026-12-20)

- OpenAI Python SDK README: https://github.com/openai/openai-python
- Groq OpenAI compatibility: https://console.groq.com/docs/openai
- OpenRouter API overview: https://openrouter.ai/docs/api-reference/overview

## Revisit when

- A provider must be supported that is not OpenAI-compatible (introduce a separate adapter).
- A provider's differences need more than configuration to absorb.
