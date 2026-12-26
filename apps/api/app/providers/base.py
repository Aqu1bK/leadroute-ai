"""The provider contract and the documented confidence rules (decision P6-3)."""

from typing import Protocol

import httpx

from app.http_retry import is_retryable_status
from app.schemas.enrichment import LeadFields, ProviderOutcome

# Decision P6-3 (amended): provider scores mean different things. Each provider
# documents its own rule here; raw scores and their kind are stored next to the
# derived confidence so nothing is lost in translation.
CONFIDENCE_RULES: dict[str, str] = {
    # Apollo reports a match_confidence label, not a number.
    "apollo": "high -> 1.0, medium -> 0.6, low -> 0.3, none/absent -> NULL",
    # Hunter's score is an email-correctness probability on a 0-100 scale.
    "hunter": "raw score (0-100) divided by 100",
    # Tavily's score is search relevance, not correctness: not derivable. The NULL is
    # deliberate — Phase 7's scoring must treat a NULL confidence as "unknown", never
    # impute a number or blend relevance into correctness.
    "tavily": "relevance is not correctness -> confidence stays NULL (deliberate; "
    "Phase 7 scoring must handle NULL explicitly)",
}


def is_retryable_provider_error(exc: BaseException) -> bool:
    """Classify a failed enrichment run (E-2 amendment, corrected 2026-12-26).

    The HTTP rule lives in :mod:`app.http_retry` and is shared with the LLM
    classifier: 5xx, 429 and 408 are retryable; 400/401/402/403/404 are terminal.
    Transport errors (timeouts, connection resets) are retryable. Anything else —
    a programming error — is terminal: it would fail identically on retry.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return is_retryable_status(exc.response.status_code)
    if isinstance(exc, httpx.TransportError):  # includes TimeoutException
        return True
    return False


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
