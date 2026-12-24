"""Waterfall flow tests with fake providers (FR-3).

Pure graph tests — no network, no database. The persistence test (provenance)
lives in test_enrichment_persistence.py.
"""

from uuid import uuid4

from app.agents.enrichment_agent import build_enrichment_graph
from app.schemas.enrichment import LeadFields, ProviderOutcome


class FakeProvider:
    """Records its calls and answers from a script (no network)."""

    def __init__(self, name: str, outcome: ProviderOutcome | None) -> None:
        self.name = name
        self._outcome = outcome
        self.calls = 0

    def enrich(self, lead: LeadFields) -> ProviderOutcome | None:
        self.calls += 1
        return self._outcome

    def credits_spent_last_call(self) -> int:
        return 0


def _usable(name: str) -> ProviderOutcome:
    return ProviderOutcome(provider=name, usable=True, data={"provider": name})


def _lead_fields() -> LeadFields:
    return LeadFields(
        lead_id=uuid4(),
        tenant_id=uuid4(),
        contact_name=None,
        contact_email=None,
        company_name=None,
        company_size=None,
        source="test",
    )


def test_first_usable_result_stops_the_waterfall() -> None:
    apollo = FakeProvider("apollo", _usable("apollo"))
    hunter = FakeProvider("hunter", None)
    tavily = FakeProvider("tavily", None)
    graph = build_enrichment_graph([apollo, hunter, tavily])
    state = graph.invoke({"lead": _lead_fields(), "attempts": [], "outcome": None})
    assert apollo.calls == 1
    assert hunter.calls == 0  # Apollo succeeded: the fallbacks never run (FR-3)
    assert tavily.calls == 0
    assert state["outcome"] is not None and state["outcome"].provider == "apollo"


def test_miss_falls_through_to_the_next_provider() -> None:
    apollo = FakeProvider("apollo", None)
    hunter = FakeProvider("hunter", _usable("hunter"))
    tavily = FakeProvider("tavily", None)
    graph = build_enrichment_graph([apollo, hunter, tavily])
    state = graph.invoke({"lead": _lead_fields(), "attempts": [], "outcome": None})
    assert apollo.calls == 1  # Apollo missed
    assert hunter.calls == 1  # Hunter was tried next
    assert tavily.calls == 0  # Hunter's usable result stopped the walk
    assert state["outcome"].provider == "hunter"


def test_all_providers_miss_terminal_state_no_crash() -> None:
    """Every provider returns None: the walk ends at END, each called once —
    no crash, no infinite retry."""
    fakes = [
        FakeProvider("apollo", None),
        FakeProvider("hunter", None),
        FakeProvider("tavily", None),
    ]
    graph = build_enrichment_graph(fakes)
    state = graph.invoke({"lead": _lead_fields(), "attempts": [], "outcome": None})
    assert state["outcome"] is None
    assert [f.calls for f in fakes] == [1, 1, 1]


def test_attempts_accumulate_across_misses() -> None:
    """The attempts reducer appends (regression: a replace reducer kept only the
    last provider's name, so the earlier misses never reached persistence or the
    credits log)."""
    fakes = [
        FakeProvider("apollo", None),
        FakeProvider("hunter", None),
        FakeProvider("tavily", None),
    ]
    graph = build_enrichment_graph(fakes)
    state = graph.invoke({"lead": _lead_fields(), "attempts": [], "outcome": None})
    assert state["attempts"] == ["apollo", "hunter", "tavily"]
