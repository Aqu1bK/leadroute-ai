"""The LLM daily budget counter against a real Postgres (decision 2026-12-26).

The in-memory count had two holes: a restart granted a fresh day's allowance,
and each worker spent the full quota on its own. Both are closed here, against
the database rather than a fake — every claim goes through ``open_session`` as
the application role, exactly as the worker makes it, so the grant in migration
0007 is proven and not assumed.

Each test uses its own provider name and removes its rows afterwards.
"""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import httpx2
import pytest
from app.config import Settings
from app.db.dependencies import open_session
from app.db.models import LlmBudgetCounter
from app.llm.budget import PostgresCounter
from app.llm.chain import (
    Provider,
    ProviderChain,
    ProvidersExhausted,
    build_client,
)
from app.repositories.llm_budget import LlmBudgetRepository
from sqlalchemy import delete, select, text

DAY = date(2026, 12, 26)
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
MIDNIGHT = datetime(2026, 12, 27, tzinfo=UTC)


@pytest.fixture
def provider_name(owner_engine) -> Iterator[str]:
    """A provider name no other test uses: the shared table needs no cleanup order."""
    name = f"test-{uuid4().hex}"
    yield name
    with owner_engine.begin() as connection:
        connection.execute(
            delete(LlmBudgetCounter).where(LlmBudgetCounter.provider.startswith(name))
        )


def test_the_count_survives_a_restart(
    database: None, settings: Settings, provider_name: str
) -> None:
    """A restarted process — a new counter object with nothing in common but the
    table — inherits the day's spend instead of starting from zero. Before
    2026-12-26 it started from zero, every time."""
    before_restart = PostgresCounter(settings)
    for expected in (1, 2, 3):
        assert before_restart.take(provider_name, DAY, 5) == expected

    after_restart = PostgresCounter(settings)
    assert after_restart.spent(provider_name, DAY) == 3  # not 0
    assert after_restart.take(provider_name, DAY, 5) == 4
    assert after_restart.take(provider_name, DAY, 5) == 5
    assert after_restart.take(provider_name, DAY, 5) is None  # and the limit holds
    assert before_restart.spent(provider_name, DAY) == 5


def test_concurrent_workers_cannot_overspend(
    database: None, settings: Settings, provider_name: str
) -> None:
    """Eight workers, each with its own counter and its own connection, race for
    a budget of 20 with 40 claims between them. Exactly 20 succeed, and the
    totals they receive are 1..20 with no gap and no repeat: every claim is one
    atomic step, so no two workers take the same slot and none exceeds the limit."""
    workers, claims_each, limit = 8, 5, 20

    def worker(_: int) -> list[int | None]:
        counter = PostgresCounter(settings)
        return [counter.take(provider_name, DAY, limit) for _ in range(claims_each)]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        batches = list(pool.map(worker, range(workers)))
    results = [total for batch in batches for total in batch]

    granted = sorted(total for total in results if total is not None)
    assert granted == list(range(1, limit + 1))  # every slot taken exactly once
    assert results.count(None) == workers * claims_each - limit  # the rest refused
    assert PostgresCounter(settings).spent(provider_name, DAY) == limit


def test_a_refused_claim_writes_nothing(
    database: None, settings: Settings, provider_name: str
) -> None:
    """The stored count is "requests claimed", never "limit plus every attempt
    that found it spent" — so what the logs report is what was sent."""
    counter = PostgresCounter(settings)
    assert counter.take(provider_name, DAY, 2) == 1
    assert counter.take(provider_name, DAY, 2) == 2
    for _ in range(5):
        assert counter.take(provider_name, DAY, 2) is None
    with open_session(settings) as session:
        used = session.scalar(
            select(LlmBudgetCounter.used).where(
                LlmBudgetCounter.provider == provider_name
            )
        )
    assert used == 2


def test_each_provider_and_day_has_its_own_budget(
    database: None, settings: Settings, provider_name: str
) -> None:
    """The key is (provider, day): one provider's spend never charges another,
    and yesterday's never charges today."""
    counter = PostgresCounter(settings)
    assert counter.take(provider_name, DAY, 1) == 1
    assert counter.take(provider_name, DAY, 1) is None  # spent for today
    assert counter.take(provider_name, DAY + timedelta(days=1), 1) == 1  # a new day
    other = f"{provider_name}-other"
    assert counter.take(other, DAY, 1) == 1  # a different provider


def _locks_held_by_other_sessions(settings: Settings) -> int:
    """How many locks OTHER sessions hold on the counter table right now."""
    with open_session(settings) as session:
        return int(
            session.scalar(
                text(
                    "SELECT count(*) FROM pg_locks "
                    "WHERE relation = 'llm_budget_counters'::regclass "
                    "AND pid <> pg_backend_pid()"
                )
            )
            or 0
        )


class Scripted:
    """A provider's server: always answers, and records what it saw."""

    def __init__(self, during_call) -> None:
        self.requests: list[httpx2.Request] = []
        self._during_call = during_call

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self._during_call()
        return httpx2.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "{}"}}]}
        )


def _chain(settings: Settings, provider_name: str, limit: int) -> ProviderChain:
    """A production-shaped chain: a fresh provider (fresh circuit) and the
    persisted counter."""
    provider = Provider(
        name=provider_name,
        base_url="https://llm.test/v1",
        api_key="key-test",
        model="test-model",
        daily_limit=limit,
    )
    return ProviderChain(
        [provider],
        strikes_to_trip=3,
        open_for=timedelta(minutes=15),
        counter=PostgresCounter(settings),
    )


def test_no_transaction_is_held_across_the_model_call(
    database: None, settings: Settings, provider_name: str
) -> None:
    """The claim is committed before the request leaves, and nothing stays open
    while the model answers — a transaction held across a network call is a
    connection and a row lock parked for seconds.

    Proven from INSIDE the HTTP handler, at the exact moment the model is
    working, by asking Postgres who holds a lock on the counter table. The
    control first shows the probe can tell the difference."""
    with open_session(settings) as uncommitted:
        LlmBudgetRepository(uncommitted).take(provider_name, DAY, 5)  # not committed
        assert _locks_held_by_other_sessions(settings) >= 1  # the probe sees it
        uncommitted.rollback()
    assert _locks_held_by_other_sessions(settings) == 0

    locks_during_the_call: list[int] = []

    def on_request() -> None:
        locks_during_the_call.append(_locks_held_by_other_sessions(settings))

    server = Scripted(on_request)
    http_client = httpx2.Client(transport=httpx2.MockTransport(server))
    _chain(settings, provider_name, 5).complete(
        [{"role": "user", "content": "hi"}],
        build_client=lambda provider: build_client(provider, http_client=http_client),
        now=NOW,
    )
    assert locks_during_the_call == [0]  # one request, no lock held while it ran
    assert PostgresCounter(settings).spent(provider_name, DAY) == 1


def test_a_restarted_chain_does_not_get_a_fresh_budget(
    database: None, settings: Settings, provider_name: str
) -> None:
    """The reported hole, end to end: "every dev-server restart grants a fresh
    100 requests". One process spends a budget of two; a second process — new
    provider, new circuit, new counter object — is refused and told when the
    budget returns, and no third request reaches the provider."""
    server = Scripted(lambda: None)
    http_client = httpx2.Client(transport=httpx2.MockTransport(server))
    build = lambda provider: build_client(provider, http_client=http_client)  # noqa: E731
    for _ in range(2):
        _chain(settings, provider_name, 2).complete(
            [{"role": "user", "content": "hi"}], build_client=build, now=NOW
        )
    with pytest.raises(ProvidersExhausted) as caught:
        _chain(settings, provider_name, 2).complete(
            [{"role": "user", "content": "hi"}], build_client=build, now=NOW
        )
    assert caught.value.retry_at == MIDNIGHT  # when the budget returns
    assert len(server.requests) == 2  # a third request was never sent
