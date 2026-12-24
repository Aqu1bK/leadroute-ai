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
    """The waterfall's working state, threaded through every node."""

    lead: LeadFields
    # Append, not replace: every attempted provider must reach persistence and the
    # credits log — a replaced list kept only the last provider's name, losing the
    # misses (and the credits they spent).
    attempts: Annotated[list[str], lambda attempts, update: list(attempts) + update]
    outcome: ProviderOutcome | None


def build_enrichment_graph(
    providers: Sequence[EnrichmentProvider],
) -> Any:
    """Compile the waterfall over ``providers`` in the given order (FR-3).

    The conditional edge after each provider routes to the next one when no usable
    result exists yet, and to END when one does — "stopping at the first provider
    that returns usable data".
    """
    graph = StateGraph(WaterfallState)

    def node_for(
        provider: EnrichmentProvider,
    ) -> Callable[[WaterfallState], dict[str, Any]]:
        def node(state: WaterfallState) -> dict[str, Any]:
            if state["outcome"] is not None:
                return {}  # A previous provider already produced a usable result.
            outcome = provider.enrich(state["lead"])
            update: dict[str, Any] = {"attempts": [provider.name]}
            if outcome is not None:
                update["outcome"] = outcome
            return update

        return node

    for provider in providers:
        # type-ignore: langgraph 1.3.5's add_node overloads reject the factory
        # closure's type even though it is exactly the shape the overload wants
        # (the redundant-cast note proves the type matches); the waterfall tests
        # prove the runtime behavior.
        graph.add_node(
            provider.name,
            node_for(provider),
        )  # type: ignore[call-overload]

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
