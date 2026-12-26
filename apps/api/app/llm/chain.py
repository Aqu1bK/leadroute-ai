"""The LLM provider chain and the free-tier budget guard (decision 2026-12-26).

Two OpenAI-compatible providers, tried in order — Groq primary, OpenRouter
fallback. Scoring asks the chain for one completion; the chain decides who is
allowed to receive it.

Why a guard at all: on a free tier the budget IS the product constraint. Groq's
free tier allows 10 requests/minute and 100/day per model; OpenRouter's ``:free``
models share 20/minute and 50/day across the whole account (both verified on the
providers' pages, 2026-12-26). Unguarded, a burst of leads spends the day's
budget in minutes and every later lead is stamped terminal.

Two mechanisms, because the limits have two shapes:

- **Daily counter** — the per-day ceiling. Once a provider's day is spent it is
  skipped until the UTC day rolls over, so the fallback carries the rest.
- **Circuit breaker** — the per-minute ceiling. ``strikes`` consecutive 429s open
  the circuit for ``open_for``; the provider is skipped until then and the count
  resets on any success. A 429 that the daily counter can still see as "plenty
  left" is exactly the case this catches.

State is in memory, per process. That is deliberate and bounded: it protects a
single worker against a burst, which is the failure a demo or a first live run
actually has. It is NOT a cross-instance guarantee — see the module's note on
what a multi-worker deployment needs instead.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import httpx2
import openai
from openai import OpenAI
from openai.types.chat import (
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
)

from app.config import Settings
from app.http_retry import is_retryable_status
from app.schemas.scoring import STRICT_WIRE_SCHEMA


class ProvidersExhausted(Exception):
    """No provider could be used: every one is unconfigured, over budget, or
    tripped. Raised, not returned as None, so a caller cannot mistake "nobody
    answered" for an empty reply."""


@dataclass
class _Budget:
    """One provider's spend and circuit state for the current UTC day."""

    day: date
    used: int = 0
    strikes: int = 0
    open_until: datetime | None = None

    def rolls_over(self, today: date) -> None:
        if self.day != today:
            self.day, self.used, self.strikes, self.open_until = today, 0, 0, None


@dataclass
class Provider:
    """One OpenAI-compatible endpoint and what it is allowed to spend."""

    name: str
    base_url: str
    api_key: str
    model: str
    daily_limit: int
    json_schema: bool = True
    temperature: float = 0.0
    _state: _Budget = field(default_factory=lambda: _Budget(date.min), repr=False)

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


class ProviderChain:
    """Tries each configured provider in order, within its budget."""

    def __init__(
        self, providers: list[Provider], *, strikes_to_trip: int, open_for: timedelta
    ) -> None:
        self._providers = providers
        self._strikes_to_trip = strikes_to_trip
        self._open_for = open_for
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._providers)

    def _available(self, provider: Provider, now: datetime) -> str | None:
        """Why ``provider`` must be skipped right now, or None if it may be used."""
        if not provider.configured:
            return "no key configured"
        state = provider._state
        state.rolls_over(now.date())
        if state.open_until and now < state.open_until:
            return f"circuit open until {state.open_until:%H:%M:%S}"
        if state.used >= provider.daily_limit:
            return f"daily budget spent ({state.used}/{provider.daily_limit})"
        return None

    def complete(
        self,
        messages: list[ChatCompletionMessageParam],
        *,
        build_client: Callable[[Provider], OpenAI],
        now: datetime | None = None,
    ) -> tuple[str, str]:
        """Return ``(text, provider_name)`` from the first provider that answers.

        ``build_client`` constructs the SDK client (injected, so tests never open
        a socket). A retryable failure — 429, 5xx, 408 — or an empty reply moves
        on to the next provider; a terminal one (bad key, bad request) is raised
        at once, because the next provider would not fix our request.
        """
        now = now or datetime.now(UTC)
        skipped: list[str] = []
        last_error: Exception | None = None
        for provider in self._providers:
            with self._lock:
                reason = self._available(provider, now)
                if reason is None:
                    provider._state.used += 1
            if reason is not None:
                skipped.append(f"{provider.name}: {reason}")
                continue
            try:
                text = self._call(provider, messages, build_client)
            except openai.APIStatusError as exc:
                if not is_retryable_status(exc.status_code):
                    raise  # terminal: the request itself is wrong
                last_error = exc
                self._record_strike(provider, now)
                skipped.append(f"{provider.name}: HTTP {exc.status_code}")
                continue
            except openai.APIConnectionError as exc:
                last_error = exc
                self._record_strike(provider, now)
                skipped.append(f"{provider.name}: connection error")
                continue
            if not text.strip():
                skipped.append(f"{provider.name}: empty reply")
                continue
            with self._lock:
                provider._state.strikes = 0
            return text, provider.name
        raise ProvidersExhausted(
            "; ".join(skipped) or "no providers configured"
        ) from last_error

    def _record_strike(self, provider: Provider, now: datetime) -> None:
        with self._lock:
            state = provider._state
            state.strikes += 1
            if state.strikes >= self._strikes_to_trip:
                state.open_until = now + self._open_for
                state.strikes = 0

    def _call(
        self,
        provider: Provider,
        messages: list[ChatCompletionMessageParam],
        build_client: Callable[[Provider], OpenAI],
    ) -> str:
        client = build_client(provider)
        # Literal keyword arguments, not a splatted dict: mypy checks this call
        # against the SDK's overloads, so a malformed response_format is a type
        # error here rather than a 400 on the first live call.
        if provider.json_schema:
            completion = client.chat.completions.create(
                model=provider.model,
                temperature=provider.temperature,
                messages=messages,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "scored_output",
                        "strict": True,
                        "schema": STRICT_WIRE_SCHEMA,
                    },
                },
            )
        else:
            completion = client.chat.completions.create(
                model=provider.model,
                temperature=provider.temperature,
                messages=messages,
            )
        return completion.choices[0].message.content or ""

    def status(self, now: datetime | None = None) -> dict[str, dict[str, object]]:
        """A loggable, secret-free view: spend and circuit state per provider.
        Never includes a key."""
        now = now or datetime.now(UTC)
        view: dict[str, dict[str, object]] = {}
        for provider in self._providers:
            state = provider._state
            state.rolls_over(now.date())
            view[provider.name] = {
                "configured": provider.configured,
                "model": provider.model,
                "used_today": state.used,
                "daily_limit": provider.daily_limit,
                "circuit_open_until": state.open_until.isoformat()
                if state.open_until
                else None,
            }
        return view


def build_chain(settings: Settings) -> ProviderChain:
    """The production chain from Settings: Groq primary, OpenRouter fallback."""
    groq = Provider(
        name="groq",
        base_url=settings.llm_groq_base_url,
        api_key=settings.llm_groq_api_key,
        model=settings.llm_groq_model,
        daily_limit=settings.llm_groq_daily_limit,
        json_schema=settings.llm_json_schema_response_format,
        temperature=settings.llm_temperature,
    )
    openrouter = Provider(
        name="openrouter",
        base_url=settings.llm_openrouter_base_url,
        api_key=settings.llm_openrouter_api_key,
        model=settings.llm_openrouter_model,
        daily_limit=settings.llm_openrouter_daily_limit,
        json_schema=settings.llm_json_schema_response_format,
        temperature=settings.llm_temperature,
    )
    return ProviderChain(
        [groq, openrouter],
        strikes_to_trip=settings.llm_rate_limit_strikes,
        open_for=timedelta(minutes=settings.llm_circuit_open_minutes),
    )


class ChainLlmClient:
    """The chain as an :class:`~app.llm.client.LlmClient`, so the scoring agent
    uses it unchanged. ``model_name`` reports WHO answered — which is the model
    worth storing with the score, not the first one we hoped would."""

    def __init__(
        self,
        chain: ProviderChain,
        *,
        client_builder: Callable[[Provider], OpenAI] | None = None,
    ) -> None:
        self._chain = chain
        # Named ``client_builder`` so it cannot shadow the module's ``build_client``.
        self._build: Callable[[Provider], OpenAI] = client_builder or build_client
        self.last_provider = "none"

    @property
    def model_name(self) -> str:
        return self.last_provider

    def complete(self, system: str, user: str) -> str:
        messages: list[ChatCompletionMessageParam] = [
            ChatCompletionSystemMessageParam(role="system", content=system),
            ChatCompletionUserMessageParam(role="user", content=user),
        ]
        text, self.last_provider = self._chain.complete(
            messages, build_client=self._build
        )
        return text


def build_client(
    provider: Provider, http_client: httpx2.Client | None = None
) -> OpenAI:
    """The client for one provider — the ONE place an SDK client is built, used
    by production and tests alike so a test exercises exactly what ships.

    The key comes from ``provider`` and travels only in the Authorization header.
    ``max_retries=0``: this module owns failover and the worker owns retries —
    the SDK's own retry loop would spend free-tier budget invisibly.
    """
    return OpenAI(
        base_url=provider.base_url,
        api_key=provider.api_key,
        max_retries=0,
        http_client=http_client,
    )
