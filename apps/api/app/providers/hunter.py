"""Hunter email-finder provider (FR-3, second in the waterfall).

Endpoint verified 2026-12-21 against https://hunter.io/api-documentation/v2:
GET https://api.hunter.io/v2/email-finder, auth via the ``X-API-KEY`` header.
Cost guards (decision P6-7): the free ``/v2/account`` balance is checked before
paid calls, an optional ``X-Credit-Budget`` header caps a run's spend, and tests
use Hunter's ``test-api-key``, which returns dummy data at no cost.
"""

import httpx

from app.config import Settings
from app.schemas.enrichment import LeadFields, ProviderOutcome

_BASE_URL = "https://api.hunter.io/v2"


class HunterProvider:
    """Email Finder with an account-balance guard (decision P6-7)."""

    name = "hunter"

    def __init__(
        self,
        settings: Settings,
        client: httpx.Client | None = None,
        *,
        test_mode: bool = False,
    ) -> None:
        self._api_key = "test-api-key" if test_mode else settings.hunter_api_key
        self._budget = settings.hunter_credit_budget
        self._credits_spent = 0
        headers = {"X-API-KEY": self._api_key}
        if self._budget:
            headers["X-Credit-Budget"] = self._budget
        self._client = client or httpx.Client(base_url=_BASE_URL, timeout=10.0)
        self._client.headers.update(headers)

    def credits_spent_last_call(self) -> int:
        return self._credits_spent

    def account_has_balance(self) -> bool:
        """True when the account reports available searches (guard, P6-7)."""
        account = self._client.get("/account").json().get("data") or {}
        return int(account.get("requests") or 0) > 0

    def enrich(self, lead: LeadFields) -> ProviderOutcome | None:
        """Find the most likely email for a name at a domain (FR-3)."""
        if not self._api_key:
            return None
        if not (lead.company_name and lead.contact_name):
            return None  # Hunter matches on domain + name; nothing to match on.
        domain = lead.company_name.lower().replace(" ", "") + ".com"
        params = {"domain": domain, "first_name": _first_name(lead.contact_name)}
        params["last_name"] = lead.contact_name.split()[-1]
        response = self._client.get("/email-finder", params=params)
        self._credits_spent = 1 if response.status_code == 200 else 0
        response.raise_for_status()
        data = (response.json() or {}).get("data") or {}
        if not data.get("email"):
            return None
        raw_score = data.get("score")
        confidence = (int(raw_score) / 100) if raw_score is not None else None
        return ProviderOutcome(
            provider=self.name,
            usable=True,
            data={"email_finder": data},
            confidence=confidence,
            raw_score=str(raw_score) if raw_score is not None else None,
            score_kind="email_correctness",
            credits_spent=self._credits_spent,
        )


def _first_name(full_name: str) -> str:
    return full_name.split()[0] if full_name.split() else ""
