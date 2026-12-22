"""The provider contract and the documented confidence rules (decision P6-3)."""

from typing import Protocol

from app.schemas.enrichment import LeadFields, ProviderOutcome

# Decision P6-3 (amended): provider scores mean different things. Each provider
# documents its own rule here; raw scores and their kind are stored next to the
# derived confidence so nothing is lost in translation.
CONFIDENCE_RULES: dict[str, str] = {
    # Apollo reports a match_confidence label, not a number.
    "apollo": "high -> 1.0, medium -> 0.6, low -> 0.3, none/absent -> NULL",
    # Hunter's score is an email-correctness probability on a 0-100 scale.
    "hunter": "raw score (0-100) divided by 100",
    # Tavily's score is search relevance, not correctness: not derivable.
    "tavily": "relevance is not correctness -> confidence stays NULL",
}


class EnrichmentProvider(Protocol):
    """One external enrichment source.

    Implementations return ``None`` when they have no usable data (the waterfall
    moves on) and never raise for provider-side misses — only for programming
    errors. They must respect the cost guards from decision P6-7.
    """

    name: str

    def enrich(self, lead: LeadFields) -> ProviderOutcome | None: ...

    def credits_spent_last_call(self) -> int:
        """Credits the last ``enrich`` call spent (logged per lead, P6-7)."""
        ...
