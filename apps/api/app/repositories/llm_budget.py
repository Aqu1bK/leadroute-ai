"""The LLM daily budget counter: one statement to claim, one to read.

``take`` is the whole guard. It is ONE atomic upsert that increments the count
only while it is below the limit and returns the new total — or no row at all
when the limit is already reached. Two workers calling it at once cannot both
take the last request, because neither reads a count and then writes one: the
database evaluates the condition while it holds the row's lock. A per-process
count did exactly that read-then-write, once per worker, and forgot it all on
every restart — on a 100/day quota, the whole day gone several times over.

Nothing is rolled back on a refused claim because nothing was written: the
stored count stays exactly "requests claimed", never "limit plus every attempt
that found it spent".
"""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import LlmBudgetCounter


class LlmBudgetRepository:
    """Claim from and read a provider's daily request budget."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def take(self, provider: str, day: date, limit: int) -> int | None:
        """Claim one request from ``provider``'s budget for ``day``.

        Returns the new total after the claim, or ``None`` when ``limit`` was
        already reached. The caller commits; this only issues the statement —
        and it should commit at once: a conflicting row is locked for the whole
        statement, even when the condition then refuses the claim (PostgreSQL,
        ``INSERT``: "all conflicting rows will be locked").
        """
        statement = (
            pg_insert(LlmBudgetCounter)
            .values(provider=provider, day=day, used=1)
            .on_conflict_do_update(
                index_elements=["provider", "day"],
                set_={"used": LlmBudgetCounter.used + 1, "updated_at": func.now()},
                # The condition that makes the count honest: past the limit the
                # conflict branch is skipped and RETURNING yields no row.
                where=(LlmBudgetCounter.used < limit),
            )
            .returning(LlmBudgetCounter.used)
        )
        total = self._session.execute(statement).scalar_one_or_none()
        return None if total is None else int(total)

    def spent(self, provider: str, day: date) -> int:
        """How many requests were claimed on ``day`` (0 when there is no row)."""
        used = self._session.scalar(
            select(LlmBudgetCounter.used).where(
                LlmBudgetCounter.provider == provider, LlmBudgetCounter.day == day
            )
        )
        return int(used or 0)
