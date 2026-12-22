"""Tavily web-research provider (FR-3, the AI-research fallback).

Endpoint verified 2026-12-21 against https://docs.tavily.com/documentation/
api-reference/endpoint/search: POST https://api.tavily.com/search with
``Authorization: Bearer tvly-…``. Cost guards (decision P6-7): ``search_depth``
is pinned to "basic" (1 credit) and ``auto_parameters`` is explicitly false, so
the request cannot silently escalate to the 2-credit advanced depth.
"""

import httpx

from app.config import Settings
from app.schemas.enrichment import LeadFields, ProviderOutcome

_SEARCH_URL = "https://api.tavily.com/search"


class TavilyProvider:
    """Web research fallback: relevance, not correctness (decision P6-3)."""

    name = "tavily"

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self._api_key = settings.tavily_api_key
        self._search_depth = settings.tavily_search_depth
        self._credits_spent = 0
        self._client = client or httpx.Client(
            headers={"Authorization": f"Bearer {self._api_key}"},
            timeout=15.0,
        )

    def credits_spent_last_call(self) -> int:
        return self._credits_spent

    def enrich(self, lead: LeadFields) -> ProviderOutcome | None:
        """Research the contact + company when no email provider matched."""
        if not self._api_key:
            return None
        query_parts = [part for part in (lead.contact_name, lead.company_name) if part]
        if not query_parts:
            return None
        response = self._client.post(
            _SEARCH_URL,
            json={
                "query": " ".join(query_parts),
                "search_depth": self._search_depth,
                "auto_parameters": False,
            },
        )
        self._credits_spent = 2 if self._search_depth == "advanced" else 1
        response.raise_for_status()
        results = (response.json() or {}).get("results") or []
        if not results:
            return None
        return ProviderOutcome(
            provider=self.name,
            usable=True,
            data={"results": results},
            confidence=None,
            raw_score=str(results[0].get("score")) if results else None,
            score_kind="search_relevance",
            credits_spent=self._credits_spent,
        )
