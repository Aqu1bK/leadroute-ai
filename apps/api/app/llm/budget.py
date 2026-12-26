"""Where the LLM daily budget count lives: Postgres, keyed by (provider, day).

An in-process counter granted every restart a fresh day's allowance and let
each worker spend the full quota on its own — on a 100/day free tier that is
the whole day gone by breakfast. So the count is persisted and every claim is
one atomic statement (:meth:`app.repositories.llm_budget.LlmBudgetRepository.take`).

:class:`PostgresCounter` opens its own short session per touch and commits at
once. The chain calls it BEFORE a model call, and nothing here stays open while
the model thinks: a transaction held across a network call is a connection and
a row lock parked for seconds.

The circuit breaker is deliberately NOT here. It rests a provider because THIS
process just hit a per-minute limit; persisting it would let one worker's bad
luck switch the provider off for all of them. It stays in memory, in the chain.
"""

import threading
from datetime import date
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.db.dependencies import open_session
from app.repositories.llm_budget import LlmBudgetRepository


class BudgetStoreError(Exception):
    """The count could not be read or claimed, so the budget is UNKNOWN.

    Nothing was sent to a provider — the claim comes first — so the state is
    untouched and a later attempt can simply try again. RETRYABLE: a database
    hiccup must not become a lead's terminal failure.
    """


class BudgetCounter(Protocol):
    """What the chain needs from a daily counter."""

    def take(self, provider: str, day: date, limit: int) -> int | None:
        """Claim one request. The new total, or ``None`` when ``limit`` is reached."""
        ...

    def spent(self, provider: str, day: date) -> int:
        """How many requests have been claimed on ``day``."""
        ...


class MemoryCounter:
    """The count in one process, under a lock.

    For tests and single-process tooling ONLY. A restart forgets it and a second
    worker cannot see it — which is the very bug :class:`PostgresCounter` fixes —
    so the chain has no default counter: a caller must name one.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._used: dict[tuple[str, date], int] = {}

    def take(self, provider: str, day: date, limit: int) -> int | None:
        with self._lock:
            used = self._used.get((provider, day), 0)
            if used >= limit:
                return None
            self._used[(provider, day)] = used + 1
            return used + 1

    def spent(self, provider: str, day: date) -> int:
        with self._lock:
            return self._used.get((provider, day), 0)


class PostgresCounter:
    """The count in Postgres: one number shared by every worker, kept across restarts.

    Connects as the application role through the same factory the rest of the
    app uses (``open_session``). The table is not tenant-scoped and has no row
    policy, so no tenant needs binding here.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def take(self, provider: str, day: date, limit: int) -> int | None:
        try:
            with open_session(self._settings) as session:
                total = LlmBudgetRepository(session).take(provider, day, limit)
                session.commit()
        except SQLAlchemyError as exc:
            raise BudgetStoreError(f"could not claim from {provider}'s budget") from exc
        return total

    def spent(self, provider: str, day: date) -> int:
        try:
            with open_session(self._settings) as session:
                return LlmBudgetRepository(session).spent(provider, day)
        except SQLAlchemyError as exc:
            raise BudgetStoreError(f"could not read {provider}'s budget") from exc
