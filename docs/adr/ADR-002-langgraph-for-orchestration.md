# ADR-002: LangGraph for orchestration

- **Status**: Accepted (build plan v1.0) · 2026-12-20
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-001](ADR-001-python-fastapi-backend.md) · [ADR-005](ADR-005-deepeval-for-ci.md) · [architecture.md](../architecture.md)

## Context

Three pipelines run in the background: enrichment (try providers in order, fall back on failure),
scoring (call an LLM, validate the output, retry once on a schema violation) and routing (evaluate
ordered rules, deliver a webhook, retry on failure). Each is a multi-step process with fallbacks
and a shared state that later steps depend on. Each must be testable without a network.

The build plan names LangGraph. Its section heading says "LangGraph over CrewAI/AutoGen", a
comparison that needs re-checking because the landscape changed.

## Decision

Express each pipeline as a LangGraph state graph. Graph nodes are thin wrappers: they call pure,
typed functions that hold the real logic and are tested directly.

## Consequences

**Positive**

- **Order and fallbacks are explicit.** The Graph API exposes `StateGraph`, `add_node`, `add_edge`
  and `add_edge` with `START` and `END`, so "which step follows which" is visible in one file
  ([Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)).
- **State is declared, not improvised.** State lives in named channels; a channel can carry a
  reducer that defines how updates merge (same source).
- **Durable execution is available when needed.** LangGraph's overview describes "durable
  execution, streaming, and human-in-the-loop" and positions it for cases that need "explicit
  control over state and control flow" ([overview](https://docs.langchain.com/oss/python/langgraph/overview)).
- **No agency we do not want.** The same overview states LangGraph "does not prescribe prompts or
  agent architecture", which suits a deterministic pipeline.

**Negative**

- **A dependency and a learning curve.** Graph concepts (channels, reducers, checkpointers) must be
  understood by anyone changing a pipeline.
- **Possible over-engineering.** Today's pipelines are mostly linear. If the graph adds ceremony
  without adding value, it should be removed (see below).
- **Documentation moves.** The `langchain-ai.github.io` URLs in the build plan now redirect to
  `docs.langchain.com`.

## Alternatives considered

| Alternative | Assessment |
|---|---|
| **AutoGen** | Not an option: its repository is "archived and no longer maintained by Microsoft", which directs new users to Microsoft Agent Framework ([README](https://github.com/microsoft/autogen)). |
| **CrewAI** | Viable. It combines "Crews" (teams of autonomous agents) with "Flows" (structured, event-driven workflows) ([introduction](https://docs.crewai.com/en/introduction)). Its strength is autonomous role-playing agents, which this pipeline does not need. |
| **Plain Python functions called from Inngest steps** | The smallest design. It is the benchmark LangGraph has to beat: if a graph does not make a pipeline clearer than three functions and an `if`, use the functions. |

## Sources (accessed 2026-12-20)

- LangGraph overview: https://docs.langchain.com/oss/python/langgraph/overview
- LangGraph Graph API: https://docs.langchain.com/oss/python/langgraph/graph-api
- AutoGen README: https://github.com/microsoft/autogen
- CrewAI introduction: https://docs.crewai.com/en/introduction

## Revisit when

- A pipeline is better expressed as plain functions (remove the graph for that pipeline).
- A step needs to pause for human approval or resume after a long wait (checkpointing becomes necessary).
