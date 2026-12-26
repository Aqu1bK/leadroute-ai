"""The provider chain and the free-tier budget guard (decision 2026-12-26).

Every test runs against ``httpx2.MockTransport`` — a scripted server per
provider — so failover, budgets and the circuit breaker are exercised at the real
HTTP boundary with no network and no spend. The numbers are the providers'
published free-tier limits, verified on their pages (see RESEARCH_LOG, 2026-12-26).
"""

from datetime import UTC, datetime, timedelta

import httpx2
import openai
import pytest
from app.llm.chain import (
    ChainLlmClient,
    Provider,
    ProviderChain,
    ProvidersExhausted,
    build_client,
)
from openai import OpenAI

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
GOOD = '{"score": 80, "reasoning": "fits", "flags": []}'


def _ok(text: str = GOOD) -> httpx2.Response:
    return httpx2.Response(
        200, json={"choices": [{"message": {"role": "assistant", "content": text}}]}
    )


def _status(code: int, headers: dict[str, str] | None = None) -> httpx2.Response:
    return httpx2.Response(
        code, headers=headers, json={"error": {"message": f"HTTP {code}"}}
    )


class Scripted:
    """A provider's server: replies in order from a script, counts requests."""

    def __init__(self, *script: httpx2.Response) -> None:
        self.script = list(script)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.script.pop(0) if self.script else _ok()


def _provider(name: str, server: Scripted, **overrides) -> tuple[Provider, OpenAI]:
    """A provider plus its client, built by the REAL ``build_client`` with only the
    transport swapped for a scripted one — so every test exercises the production
    path, including the key travelling in the Authorization header."""
    provider = Provider(
        name=name,
        base_url=f"https://{name}.test/v1",
        api_key=f"key-{name}",
        model=f"{name}-model",
        daily_limit=overrides.pop("daily_limit", 100),
        **overrides,
    )
    client = build_client(
        provider, http_client=httpx2.Client(transport=httpx2.MockTransport(server))
    )
    return provider, client


def _chain(
    *pairs, strikes: int = 3, open_minutes: int = 15
) -> tuple[ProviderChain, dict[str, OpenAI]]:
    clients = {p.name: c for p, c in pairs}
    chain = ProviderChain(
        [p for p, _ in pairs],
        strikes_to_trip=strikes,
        open_for=timedelta(minutes=open_minutes),
    )
    return chain, clients


def _messages() -> list:
    return [{"role": "user", "content": "hi"}]


# ---- failover ------------------------------------------------------------------------


def test_primary_answers_and_is_not_asked_twice() -> None:
    groq, g_client = _provider("groq", Scripted(_ok()))
    router, r_client = _provider("openrouter", Scripted(_ok()))
    chain, clients = _chain((groq, g_client), (router, r_client))
    text, who = chain.complete(
        _messages(), build_client=lambda p: clients[p.name], now=NOW
    )
    assert (text, who) == (GOOD, "groq")
    assert groq._state.used == 1
    assert router._state.used == 0  # the fallback was never touched


def test_429_on_primary_falls_back_to_secondary() -> None:
    """The free tier's commonest error: the lead is scored, by someone."""
    groq, g_client = _provider("groq", Scripted(_status(429, {"Retry-After": "60"})))
    router, r_client = _provider("openrouter", Scripted(_ok()))
    chain, clients = _chain((groq, g_client), (router, r_client))
    text, who = chain.complete(
        _messages(), build_client=lambda p: clients[p.name], now=NOW
    )
    assert (text, who) == (GOOD, "openrouter")


def test_5xx_on_primary_falls_back() -> None:
    groq, g_client = _provider("groq", Scripted(_status(503)))
    router, r_client = _provider("openrouter", Scripted(_ok()))
    chain, clients = _chain((groq, g_client), (router, r_client))
    _, who = chain.complete(
        _messages(), build_client=lambda p: clients[p.name], now=NOW
    )
    assert who == "openrouter"


def test_empty_reply_falls_back() -> None:
    groq, g_client = _provider("groq", Scripted(_ok("   ")))
    router, r_client = _provider("openrouter", Scripted(_ok()))
    chain, clients = _chain((groq, g_client), (router, r_client))
    text, who = chain.complete(
        _messages(), build_client=lambda p: clients[p.name], now=NOW
    )
    assert who == "openrouter"


def test_terminal_error_is_raised_not_failed_over() -> None:
    """A 401 is OUR key being wrong — the next provider would hit the same wall
    for its own reasons, and masking it behind a fallback hides the misconfiguration."""
    groq, g_client = _provider("groq", Scripted(_status(401)))
    router, r_client = _provider("openrouter", Scripted(_ok()))
    chain, clients = _chain((groq, g_client), (router, r_client))
    with pytest.raises(openai.AuthenticationError):
        chain.complete(_messages(), build_client=lambda p: clients[p.name], now=NOW)


def test_everyone_failing_raises_exhausted_with_every_reason() -> None:
    groq, g_client = _provider("groq", Scripted(_status(429)))
    router, r_client = _provider("openrouter", Scripted(_status(503)))
    chain, clients = _chain((groq, g_client), (router, r_client))
    with pytest.raises(ProvidersExhausted) as caught:
        chain.complete(_messages(), build_client=lambda p: clients[p.name], now=NOW)
    assert "groq: HTTP 429" in str(caught.value)
    assert "openrouter: HTTP 503" in str(caught.value)


# ---- budget --------------------------------------------------------------------------


def test_daily_budget_spent_skips_provider_and_falls_back() -> None:
    groq, g_client = _provider("groq", Scripted(), daily_limit=2)
    router, r_client = _provider("openrouter", Scripted())
    chain, clients = _chain((groq, g_client), (router, r_client))
    build = lambda p: clients[p.name]  # noqa: E731
    for _ in range(2):
        chain.complete(_messages(), build_client=build, now=NOW)
    _, who = chain.complete(_messages(), build_client=build, now=NOW)
    assert who == "openrouter"  # the day's two Groq requests are spent
    assert groq._state.used == 2  # and not overspent by the attempt


def test_budget_resets_on_a_new_utc_day() -> None:
    groq, g_client = _provider("groq", Scripted(), daily_limit=1)
    chain, clients = _chain((groq, g_client))
    build = lambda p: clients[p.name]  # noqa: E731
    chain.complete(_messages(), build_client=build, now=NOW)
    with pytest.raises(ProvidersExhausted):
        chain.complete(_messages(), build_client=build, now=NOW)
    _, who = chain.complete(
        _messages(), build_client=build, now=NOW + timedelta(days=1)
    )
    assert who == "groq"  # a new day, a new budget


def test_unconfigured_provider_is_skipped_without_a_request() -> None:
    """A demo with one key still works; the other is never called."""
    groq, g_client = _provider("groq", Scripted())
    groq.api_key = ""
    server = Scripted(_ok())
    router, r_client = _provider("openrouter", server)
    chain, clients = _chain((groq, g_client), (router, r_client))
    _, who = chain.complete(
        _messages(), build_client=lambda p: clients[p.name], now=NOW
    )
    assert who == "openrouter"
    assert groq._state.used == 0  # never counted: skipped, not sent


# ---- circuit breaker -----------------------------------------------------------------


def test_consecutive_429s_open_the_circuit() -> None:
    groq, g_client = _provider("groq", Scripted(*[_status(429)] * 3))
    router, r_client = _provider(
        "openrouter",
        Scripted(),
    )
    chain, clients = _chain((groq, g_client), (router, r_client))
    build = lambda p: clients[p.name]  # noqa: E731
    for _ in range(3):
        chain.complete(_messages(), build_client=build, now=NOW)
    assert groq._state.open_until == NOW + timedelta(minutes=15)


def test_open_circuit_skips_the_provider_without_a_request() -> None:
    groq, g_client = _provider("groq", Scripted(*[_status(429)] * 3))
    router, r_client = _provider("openrouter", Scripted())
    chain, clients = _chain((groq, g_client), (router, r_client))
    build = lambda p: clients[p.name]  # noqa: E731
    for _ in range(3):
        chain.complete(_messages(), build_client=build, now=NOW)
    _, who = chain.complete(
        _messages(), build_client=build, now=NOW + timedelta(seconds=1)
    )
    assert who == "openrouter"
    assert (
        groq._state.used == 3
    )  # a fourth request was never counted: skipped, not sent


def test_circuit_closes_after_the_open_window() -> None:
    groq, g_client = _provider("groq", Scripted(*[_status(429)] * 3, _ok()))
    router, r_client = _provider("openrouter", Scripted())
    chain, clients = _chain((groq, g_client), (router, r_client))
    build = lambda p: clients[p.name]  # noqa: E731
    for _ in range(3):
        chain.complete(_messages(), build_client=build, now=NOW)
    _, who = chain.complete(
        _messages(), build_client=build, now=NOW + timedelta(minutes=16)
    )
    assert who == "groq"


def test_a_success_resets_the_strike_count() -> None:
    groq, g_client = _provider("groq", Scripted(_status(429), _status(429), _ok()))
    router, r_client = _provider(
        "openrouter",
        Scripted(),
    )
    chain, clients = _chain((groq, g_client), (router, r_client))
    build = lambda p: clients[p.name]  # noqa: E731
    for _ in range(3):
        chain.complete(_messages(), build_client=build, now=NOW)
    assert groq._state.open_until is None  # two strikes, then a success: never tripped
    assert groq._state.strikes == 0


# ---- secrets and observability -------------------------------------------------------


def test_status_never_exposes_a_key() -> None:
    groq, g_client = _provider("groq", Scripted(_ok()))
    router, r_client = _provider("openrouter", Scripted(_ok()))
    chain, clients = _chain((groq, g_client), (router, r_client))
    chain.complete(_messages(), build_client=lambda p: clients[p.name], now=NOW)
    view = chain.status(now=NOW)
    assert "key-groq" not in repr(view) and "key-openrouter" not in repr(view)
    assert view["groq"]["used_today"] == 1
    assert view["groq"]["model"] == "groq-model"


def test_the_key_travels_only_in_the_authorization_header() -> None:
    server = Scripted(_ok())
    groq, g_client = _provider("groq", server)
    chain, clients = _chain((groq, g_client))
    chain.complete(_messages(), build_client=lambda p: clients[p.name], now=NOW)
    request = server.requests[0]
    assert request.headers["authorization"] == "Bearer key-groq"
    assert b"key-groq" not in request.content  # never in the body


def test_wire_schema_is_what_goes_out_not_the_pydantic_one() -> None:
    """End to end at the HTTP boundary: the strict-valid schema is on the wire."""
    import json

    server = Scripted(_ok())
    groq, g_client = _provider("groq", server)
    chain, clients = _chain((groq, g_client))
    chain.complete(_messages(), build_client=lambda p: clients[p.name], now=NOW)
    body = json.loads(server.requests[0].content)
    sent = body["response_format"]["json_schema"]
    assert sent["strict"] is True
    assert sent["schema"]["required"] == ["score", "reasoning", "flags"]
    assert "title" not in json.dumps(sent["schema"])


# ---- the adapter ---------------------------------------------------------------------


def test_chain_client_reports_who_answered() -> None:
    groq, g_client = _provider("groq", Scripted(_status(429)))
    router, r_client = _provider("openrouter", Scripted(_ok()))
    chain, clients = _chain((groq, g_client), (router, r_client))
    client = ChainLlmClient(chain, client_builder=lambda p: clients[p.name])
    assert client.complete("system", "user") == GOOD
    assert client.model_name == "openrouter"  # stored with the score: who answered
