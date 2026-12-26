"""Operational state for the LLM layer: the per-day budget counter.

Not an account table and not tenant-scoped. The free-tier quota belongs to OUR
provider key and is shared by every tenant, so this table carries no
``tenant_id`` and no tenant policy (unlike the tables in ``account.py`` and
``leads.py``); the application role gets an explicit grant in migration 0007,
the same arrangement as ``roles``.

It exists because an in-memory count granted every process restart a fresh
day's allowance, and let two workers each spend the full quota. The statements
that change and read it live with the other repositories
(:class:`app.repositories.llm_budget.LlmBudgetRepository`).
"""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class LlmBudgetCounter(Base):
    """One provider's spend on one UTC day. Keyed by (provider, day).

    ``used`` is requests CLAIMED — sent or failed, each claim is one request we
    made — and never exceeds the provider's limit: a claim past the limit is
    refused without writing (see the repository's ``take``).
    """

    __tablename__ = "llm_budget_counters"

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
