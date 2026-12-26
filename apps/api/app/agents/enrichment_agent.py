"""The enrichment waterfall as a LangGraph state machine (FR-3, decision P6-2).

Providers run in order — Apollo, Hunter, Tavily (FR-3) — and the conditional edge
after each node stops the walk at the first usable result. A node whose provider
returns ``None`` leaves the state untouched, so the graph falls through to the next
provider. The graph is built from a provider list, which keeps it testable with
fakes (no network in tests, per the Phase 4 no-network rule).
"""

from collections.abc import Callable, Sequence
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.providers.base import EnrichmentProvider
from app.schemas.enrichment import LeadFields, ProviderOutcome


class WaterfallState(TypedDict):
    """The waterfall's working state, threaded through every node.

    ``attempts`` is **per-run** (entry blocker B3, 2026-12-24): it accumulates
    across the providers of one ``graph.invoke`` — the run — and resets on the
    next one, because ``run_enrichment`` initializes it to ``[]`` for every
    invoke and an Inngest retry re-invokes from scratch (LangGraph's
    fault-tolerance doc: "a retry re-runs the entire node function from the
    start"; "graph writes from a failed attempt are discarded"). Within the run
    the reducer appends — LangGraph's state doc warns that a merging reducer
    must be cleared explicitly between attempts and provides ``Overwrite`` for
    reset semantics; the explicit ``[]`` input is that reset.
    """

    lead: LeadFields
    # Append, not replace: every attempted provider must reach persistence and the
    # credits log — a replaced list kept only the last provider's name, losing the
    # misses (and the credits they spent).
    attempts: Annotated[list[str], lambda attempts, update: list(attempts) + update]
    outcome: ProviderOutcome | None


def build_enrichment_graph(
    providers: Sequence[EnrichmentProvider],
    on_attempt: Callable[[EnrichmentProvider, ProviderOutcome | None], None]
    | None = None,
) -> Any:
    """Compile the waterfall over ``providers`` in the given order (FR-3).

    The conditional edge after each provider routes to the next one when no usable
    result exists yet, and to END when one does — "stopping at the first provider
    that returns usable data".

    ``on_attempt`` (entry blocker B1) is called the moment a provider's call
    returns — before the next node can raise — so a billed attempt is persisted
    immediately and a retry can never re-run it. Without it (the pure flow
    tests) the nodes only thread state.
    """
    graph: StateGraph[WaterfallState] = StateGraph(WaterfallState)

    def node_for(
        provider: EnrichmentProvider,
    ) -> Callable[[WaterfallState], dict[str, Any]]:
        def node(state: WaterfallState) -> dict[str, Any]:
            if state["outcome"] is not None:
                return {}  # A previous provider already produced a usable result.
            outcome = provider.enrich(state["lead"])
            if on_attempt is not None:
                on_attempt(provider, outcome)
            update: dict[str, Any] = {"attempts": [provider.name]}
            if outcome is not None:
                update["outcome"] = outcome
            return update

        return node

    for provider in providers:
        # langgraph's StateNode alias stacks ten generic protocols
        # (langgraph/graph/_node.py — its own TODO calls the typing provisional);
        # a cold mypy reports the plain callable the official quickstart passes as
        # `_Node[Never]` — OBSERVED, on this line, 2026-12-26 and before it. The
        # callable is hoisted into a named local so the ignore sits on a short line
        # a formatter cannot wrap: an earlier ignore sat on a closing paren, a
        # reflow moved the error's attributed line away from it, and it silently
        # stopped matching (run #31). Why cold run #30 had passed on byte-identical
        # code is a HYPOTHESIS about mypy's analysis state, not a finding — this
        # ignore depends only on the observation above.
        node: Callable[[WaterfallState], dict[str, Any]] = node_for(provider)
        graph.add_node(provider.name, node)  # type: ignore[arg-type]

    for index, provider in enumerate(providers):
        if index + 1 < len(providers):
            next_name = providers[index + 1].name

            def route(state: WaterfallState, next_name: str = next_name) -> str:
                # Default-arg binding: the closure must remember THIS provider's
                # successor, not the last value the loop assigned (ruff B023).
                return next_name if state["outcome"] is None else END

            graph.add_conditional_edges(provider.name, route, [next_name, END])
        else:
            graph.add_edge(provider.name, END)

    if providers:
        graph.add_edge(START, providers[0].name)
    return graph.compile()
