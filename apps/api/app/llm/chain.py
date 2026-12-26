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

- **Daily counter** — the per-day ceiling. Persisted in Postgres, one row per
  (provider, UTC day), so every worker shares one count and a restart inherits
  it (:mod:`app.llm.budget`). Once a provider's day is spent it is skipped until
  the UTC day rolls over, and the fallback carries the rest.
- **Circuit breaker** — the per-minute ceiling, in memory. ``strikes``
  consecutive 429s open the circuit for ``open_for``; the provider is skipped
  until then and the count resets on any success. A 429 that the daily counter
  still sees as "plenty left" is exactly the case this catches. It is not
  persisted on purpose: it rests a provider because THIS process hit a
  per-minute limit, and one worker's bad luck should not switch the provider
  off for all of them.

How a failure leaves this module IS the classification the worker acts on, so
each outcome is its own exception: :class:`NoProviderConfigured` (terminal),
:class:`ProvidersExhausted` (wait for a known moment) and
:class:`ProvidersFailed` (an ordinary retryable failure).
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
from app.llm.budget import BudgetCounter, PostgresCounter
from app.schemas.scoring import STRICT_WIRE_SCHEMA


class NoProviderConfigured(Exception):
    """No provider has a key. Terminal, and a configuration error: waiting cannot
    install a key, so retrying later would only fail the same way tomorrow."""


class ProvidersExhausted(Exception):
    """Nobody could be ASKED: every configured provider was skipped because its
    daily budget is spent or its circuit is open.

    ``retry_at`` is when the earliest of those lifts — a spent daily budget at
    the next UTC midnight, an open circuit when it closes. The caller waits for
    exactly that moment and then starts a fresh run.

    This is a RETRY-LATER condition, never a terminal one: a lead that meets the
    day's cap is not broken, it is early. Treating it as terminal on a worker's
    last attempt recreated the 429 bug one level up — a daily cap permanently
    failed leads (found 2026-12-26, before the first live call).

    Not to be raised when providers were asked and merely failed: that is
    :class:`ProvidersFailed`, which must NOT wait for tomorrow.
    """

    def __init__(self, message: str, *, retry_at: datetime) -> None:
        super().__init__(message)
        self.retry_at = retry_at


class ProvidersFailed(Exception):
    """Every configured provider was ASKED and none answered: each failed with a
    retryable error (429, 5xx, 408, connection) or returned an empty reply.

    An ordinary retryable failure — the caller's normal rule applies (wait per
    Retry-After, retry, stamp terminal once the attempts are spent). It is NOT
    :class:`ProvidersExhausted`: there, waiting until tomorrow is the point;
    here nothing is known to change by tomorrow, so deferring the lead for a day
    would idle a retry that costs thirty seconds.

    ``retry_at`` is set only when some OTHER provider was skipped for a reason
    that ends later (its budget returns at midnight). It is the caller's way out
    on its final attempt: rather than stamp the lead terminal, wait for that
    moment — a fallback that is down must not turn the primary's daily cap into
    a permanent failure. ``__cause__`` is the last provider's error, so the
    caller's Retry-After rule still sees the provider's own wait.
    """

    def __init__(self, message: str, *, retry_at: datetime | None = None) -> None:
        super().__init__(message)
        self.retry_at = retry_at


@dataclass
class _Circuit:
    """One provider's circuit-breaker state — process-local, by design.

    The daily request count is NOT here; it lives in Postgres
    (:mod:`app.llm.budget`) so it survives restarts and is shared by every
    worker. The breaker is different in kind — it rests a provider because THIS
    process just hit a per-minute limit — so it stays in memory.
    """

    day: date
    strikes: int = 0
    open_until: datetime | None = None

    def rolls_over(self, today: date) -> None:
        if self.day != today:
            self.day, self.strikes, self.open_until = today, 0, None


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
    _circuit: _Circuit = field(default_factory=lambda: _Circuit(date.min), repr=False)

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


def _next_utc_midnight(now: datetime) -> datetime:
    """When a UTC-daily budget returns: the next midnight, to the second."""
    tomorrow = now.astimezone(UTC).date() + timedelta(days=1)
    return datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=UTC)


def _earliest(so_far: datetime | None, candidate: datetime) -> datetime:
    return candidate if so_far is None else min(so_far, candidate)


class ProviderChain:
    """Tries each configured provider in order, within its budget.

    ``counter`` is required and has no default. The count must live somewhere
    the caller chose on purpose — ``PostgresCounter`` in production,
    ``MemoryCounter`` in tests. A default of "in memory when none is given"
    would make forgetting the persisted one look exactly like a quiet day.
    """

    def __init__(
        self,
        providers: list[Provider],
        *,
        strikes_to_trip: int,
        open_for: timedelta,
        counter: BudgetCounter,
    ) -> None:
        self._providers = providers
        self._strikes_to_trip = strikes_to_trip
        self._open_for = open_for
        self._counter = counter
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._providers)

    def _skip_reason(self, provider: Provider, now: datetime) -> str | None:
        """Why ``provider`` cannot be asked right now — configuration or circuit
        only. The daily budget is decided in :meth:`_take_budget`, atomically."""
        if not provider.configured:
            return "no key configured"
        circuit = provider._circuit
        circuit.rolls_over(now.date())
        if circuit.open_until is not None:
            if now < circuit.open_until:
                return f"circuit open until {circuit.open_until:%H:%M:%S}"
            circuit.open_until = None  # the window has passed: closed again
        return None

    def _take_budget(self, provider: Provider, now: datetime) -> bool:
        """Claim one request from today's budget. The claim IS the check.

        Atomic, and the only place the daily count changes. ``False`` means the
        day is spent; nothing was written, so the count stays what it is —
        requests claimed — and two workers cannot both take the last one.
        """
        claimed = self._counter.take(provider.name, now.date(), provider.daily_limit)
        return claimed is not None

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

        A request is charged to the day's budget when it is SENT, not when it
        succeeds: the guard bounds what we send. A failing provider's budget
        bears that, and the circuit breaker caps it — the provider is skipped
        after ``strikes_to_trip`` consecutive 429s.
        """
        now = now or datetime.now(UTC)
        skipped: list[str] = []
        last_error: Exception | None = None
        asked = False
        # When the earliest SKIPPED provider becomes askable again: its budget
        # returns at UTC midnight, its circuit closes at ``open_until``. A
        # provider that was asked and failed never sets this — nothing is known
        # to change for it at any particular hour.
        retry_at: datetime | None = None
        for provider in self._providers:
            with self._lock:
                reason = self._skip_reason(provider, now)
                lifts_at = provider._circuit.open_until
            if reason is not None:
                skipped.append(f"{provider.name}: {reason}")
                if lifts_at is not None:
                    retry_at = _earliest(retry_at, lifts_at)
                continue
            if not self._take_budget(provider, now):
                limit = provider.daily_limit
                skipped.append(f"{provider.name}: daily budget spent ({limit}/{limit})")
                retry_at = _earliest(retry_at, _next_utc_midnight(now))
                continue
            asked = True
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
                provider._circuit.strikes = 0
            return text, provider.name
        message = "; ".join(skipped) or "no providers configured"
        if not any(provider.configured for provider in self._providers):
            # Nobody is set up. Waiting cannot install a key: this IS terminal,
            # and it is a configuration error rather than a lead that is early.
            raise NoProviderConfigured(message)
        if not asked:
            # Everyone configured was skipped for a constraint that ends at a
            # known moment: wait for it, do not spend an attempt before then.
            raise ProvidersExhausted(
                message, retry_at=retry_at or _next_utc_midnight(now)
            )
        raise ProvidersFailed(message, retry_at=retry_at) from last_error

    def _record_strike(self, provider: Provider, now: datetime) -> None:
        with self._lock:
            circuit = provider._circuit
            circuit.strikes += 1
            if circuit.strikes >= self._strikes_to_trip:
                circuit.open_until = now + self._open_for
                circuit.strikes = 0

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
        Never includes a key. ``used_today`` never exceeds ``daily_limit``."""
        now = now or datetime.now(UTC)
        view: dict[str, dict[str, object]] = {}
        for provider in self._providers:
            circuit = provider._circuit
            circuit.rolls_over(now.date())
            if circuit.open_until is not None and now >= circuit.open_until:
                circuit.open_until = None
            view[provider.name] = {
                "configured": provider.configured,
                "model": provider.model,
                "used_today": self._counter.spent(provider.name, now.date()),
                "daily_limit": provider.daily_limit,
                "circuit_open_until": circuit.open_until.isoformat()
                if circuit.open_until
                else None,
            }
        return view


def build_chain(
    settings: Settings, *, counter: BudgetCounter | None = None
) -> ProviderChain:
    """The production chain from Settings: Groq primary, OpenRouter fallback.

    The daily count is persisted unless the caller supplies its own ``counter``
    (tests supply an in-memory one). Persisted is the DEFAULT on purpose: a test
    that forgets must fail loudly against a missing database, not pass quietly
    on a count that resets with the process.
    """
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
        counter=counter if counter is not None else PostgresCounter(settings),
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
