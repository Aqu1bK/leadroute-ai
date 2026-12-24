"""Provider cost-guard and provenance tests (decision P6-7, P6-3).

Every provider runs against ``httpx.MockTransport`` — no network, no credits.
The handlers capture the exact requests so the guards are proven from the bytes
that went out.
"""

import json

import httpx
from app.config import Settings
from app.providers.apollo import ApolloProvider
from app.providers.base import is_retryable_provider_error
from app.providers.hunter import HunterProvider
from app.providers.tavily import TavilyProvider
from app.schemas.enrichment import LeadFields


def _settings(**overrides: str) -> Settings:
    return Settings(_env_file=None, **overrides)


def _lead() -> LeadFields:
    from uuid import uuid4

    return LeadFields(
        lead_id=uuid4(),
        tenant_id=uuid4(),
        contact_name="Jane Doe",
        contact_email=None,
        company_name="Acme Corp",
        company_size=None,
        source="test",
    )


_BASE_URLS = {
    ApolloProvider: "https://api.apollo.io/api/v1",
    HunterProvider: "https://api.hunter.io/v2",
    TavilyProvider: "https://api.tavily.com",
}


def _mock(provider_type: type, handler) -> httpx.Client:
    """A client with the provider's real base_url (so relative paths resolve)."""
    return httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url=_BASE_URLS[provider_type],
    )


def test_apollo_sends_key_header_and_keeps_reveals_off() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["x_api_key"] = request.headers.get("x-api-key")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"person": {"match_confidence": "high", "email": "j@acme.test"}},
        )

    provider = ApolloProvider(
        _settings(apollo_api_key="k-apollo"),
        client=_mock(ApolloProvider, handler),
    )
    outcome = provider.enrich(_lead())
    assert outcome is not None and outcome.usable
    assert captured["x_api_key"] == "k-apollo"  # P6-5: header auth, not query/body
    assert captured["body"]["reveal_phone_number"] is False  # P6-7: 1 credit, not 9
    assert captured["body"]["reveal_personal_emails"] is False
    assert outcome.confidence == 1.0  # documented rule: high -> 1.0
    assert provider.credits_spent_last_call() == 1


def test_apollo_without_key_makes_no_call() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"person": {}})

    provider = ApolloProvider(
        _settings(apollo_api_key=""), client=_mock(ApolloProvider, handler)
    )
    assert provider.enrich(_lead()) is None
    assert calls == []  # BYOK guard: no key, no spend


def test_tavily_is_pinned_to_basic_depth() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "results": [{"title": "t", "url": "u", "content": "c", "score": 0.42}]
            },
        )

    provider = TavilyProvider(
        _settings(tavily_api_key="tvly-k"), client=_mock(TavilyProvider, handler)
    )
    outcome = provider.enrich(_lead())
    assert outcome is not None and outcome.usable
    assert captured["body"]["search_depth"] == "basic"  # P6-7: 1 credit, not 2
    assert captured["body"]["auto_parameters"] is False
    assert captured["auth"].startswith("Bearer tvly-")
    # P6-3: relevance is not correctness — confidence NULL, provenance kept.
    assert outcome.confidence is None
    assert outcome.score_kind == "search_relevance"
    assert outcome.raw_score == "0.42"


def test_hunter_provenance_keeps_the_raw_scale() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/account"):
            return httpx.Response(200, json={"data": {"requests": 42}})
        return httpx.Response(
            200,
            json={"data": {"email": "j@acme.test", "score": 97, "position": "CTO"}},
        )

    provider = HunterProvider(
        _settings(hunter_api_key="k-hunter"), client=_mock(HunterProvider, handler)
    )
    assert provider.account_has_balance() is True
    outcome = provider.enrich(_lead())
    assert outcome is not None and outcome.usable
    # P6-3: Hunter's score is email-correctness on a 0-100 scale.
    assert outcome.raw_score == "97"
    assert outcome.score_kind == "email_correctness"
    assert outcome.confidence == 0.97


def test_hunter_budget_header_is_sent_when_configured() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["budget"] = request.headers.get("X-Credit-Budget")
        return httpx.Response(200, json={"data": {"requests": 1}})

    provider = HunterProvider(
        _settings(hunter_api_key="k", hunter_credit_budget="budget-7"),
        client=_mock(HunterProvider, handler),
    )
    provider.account_has_balance()
    assert captured["budget"] == "budget-7"  # P6-7: a run cannot overspend


def _status_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.apollo.io/api/v1/people/match")
    response = httpx.Response(code, request=request)
    return httpx.HTTPStatusError(f"HTTP {code}", request=request, response=response)


def test_4xx_provider_errors_are_never_retryable() -> None:
    """E-2: a bad key or bad request would fail identically on retry."""
    for code in (400, 401, 403, 422):
        assert is_retryable_provider_error(_status_error(code)) is False


def test_5xx_timeouts_and_transport_errors_are_retryable() -> None:
    """E-2: server-side and transport failures may succeed on a later attempt."""
    assert is_retryable_provider_error(_status_error(500)) is True
    assert is_retryable_provider_error(_status_error(503)) is True
    request = httpx.Request("POST", "https://api.hunter.io/v2/email-finder")
    assert (
        is_retryable_provider_error(httpx.ConnectTimeout("boom", request=request))
        is True
    )
    assert (
        is_retryable_provider_error(httpx.ReadTimeout("boom", request=request)) is True
    )


def test_non_http_errors_are_not_retryable() -> None:
    """A programming error would fail identically on retry: terminal, not retry."""
    assert is_retryable_provider_error(KeyError("outcome")) is False
