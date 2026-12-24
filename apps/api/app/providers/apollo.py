"""Apollo people-enrichment provider (FR-3, first in the waterfall).

Endpoint verified 2026-12-21 against https://docs.apollo.io/reference/people-enrichment:
POST https://api.apollo.io/api/v1/people/match, auth via the ``x-api-key`` header
(query/body auth was removed in September 2024). Cost guards (decision P6-7):
``reveal_phone_number`` and ``reveal_personal_emails`` default to false — 1 credit for
the demographic match instead of up to 9 with reveals.
"""

import httpx

from app.config import Settings
from app.schemas.enrichment import LeadFields, ProviderOutcome

_BASE_URL = "https://api.apollo.io/api/v1"

_MATCH_CONFIDENCE: dict[str, float | None] = {
    "high": 1.0,
    "medium": 0.6,
    "low": 0.3,
}


class ApolloProvider:
    """People Enrichment match (decision P6-5: enrichment, not deprecated search)."""

    name = "apollo"

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self._api_key = settings.apollo_api_key
        self._reveal_phone = settings.apollo_reveal_phone_number
        self._reveal_personal_emails = settings.apollo_reveal_personal_emails
        self._credits_spent = 0
        headers = {"x-api-key": self._api_key, "Content-Type": "application/json"}
        self._client = client or httpx.Client(base_url=_BASE_URL, timeout=10.0)
        self._client.headers.update(headers)

    def credits_spent_last_call(self) -> int:
        return self._credits_spent

    def enrich(self, lead: LeadFields) -> ProviderOutcome | None:
        """Match the person; ``None`` when the key is missing or nothing matched."""
        if not self._api_key:
            return None  # No key, no call: credits are a hard constraint (P6-7).
        body: dict[str, object] = {
            "reveal_phone_number": self._reveal_phone,
            "reveal_personal_emails": self._reveal_personal_emails,
        }
        if lead.contact_email:
            body["email"] = lead.contact_email
        else:
            if lead.contact_name:
                body["name"] = lead.contact_name
            if lead.company_name:
                body["organization_name"] = lead.company_name
        response = self._client.post("/people/match", json=body)
        self._credits_spent = 1 if response.status_code == 200 else 0
        response.raise_for_status()
        person = (response.json() or {}).get("person") or {}
        if not person:
            return None
        match_confidence = person.get("match_confidence")
        confidence = _MATCH_CONFIDENCE.get(str(match_confidence).lower())
        return ProviderOutcome(
            provider=self.name,
            usable=bool(person.get("email") or person.get("organization")),
            data={"person": person},
            confidence=confidence,
            raw_score=match_confidence,
            score_kind="match_confidence",
            credits_spent=self._credits_spent,
        )
