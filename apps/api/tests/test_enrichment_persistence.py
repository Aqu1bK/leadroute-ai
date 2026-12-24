"""Provenance persistence tests (decision P6-3, amended).

The provider's raw score, its scale and the score-kind are stored inside the
enrichment row's JSONB beside the derived confidence — Hunter's 0-100
email-correctness and Tavily's 0-1 search relevance must never be merged into
one number.
"""

from uuid import UUID

from app.db.models import Enrichment
from app.repositories.enrichments import EnrichmentsRepository
from app.schemas.enrichment import LeadFields, ProviderOutcome
from app.services.enrichment import run_enrichment
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker


class _StubProvider:
    """One provider that always answers with this outcome (no network)."""

    name = "stub"

    def __init__(self, outcome: ProviderOutcome) -> None:
        self._outcome = outcome
        self.name = outcome.provider
        self.credits = 1

    def enrich(self, lead: LeadFields) -> ProviderOutcome:
        return self._outcome

    def credits_spent_last_call(self) -> int:
        return self.credits


class _MissSpender:
    """A provider that misses but still spent one credit on the call."""

    name = "apollo"

    def enrich(self, lead: LeadFields) -> None:
        return None

    def credits_spent_last_call(self) -> int:
        return 1


def _run(
    session: Session, tenant_id: UUID, lead_id: UUID, outcome: ProviderOutcome
) -> str:
    return run_enrichment(
        session, [_StubProvider(outcome)], tenant_id=tenant_id, lead_id=lead_id
    )


def test_hunter_provenance_persists_raw_score_scale_and_kind(
    database: None, owner_engine, isolated_tenants
) -> None:
    outcome = ProviderOutcome(
        provider="hunter",
        usable=True,
        data={"email_finder": {"email": "jane@acme.test"}},
        confidence=0.97,  # documented rule: 97 / 100
        raw_score="97",
        score_kind="email_correctness",
        credits_spent=1,
    )
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        status = _run(
            session,
            tenant_id=isolated_tenants.tenant_b_id,
            lead_id=isolated_tenants.lead_b_id,
            outcome=outcome,
        )
        assert status == "enriched"
        row = session.scalars(
            select(Enrichment).where(Enrichment.lead_id == isolated_tenants.lead_b_id)
        ).one()
    assert row.provider == "hunter"
    assert row.status == "succeeded"
    assert row.data["raw_score"] == "97"
    assert row.data["score_kind"] == "email_correctness"
    assert float(row.confidence) == 0.97
    assert row.data["email_finder"]["email"] == "jane@acme.test"


def test_tavily_relevance_keeps_confidence_null(
    database: None, owner_engine, isolated_tenants
) -> None:
    outcome = ProviderOutcome(
        provider="tavily",
        usable=True,
        data={"results": [{"title": "t", "url": "u", "content": "c", "score": 0.42}]},
        confidence=None,  # P6-3 amended: relevance is not correctness
        raw_score="0.42",
        score_kind="search_relevance",
        credits_spent=1,
    )
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        status = _run(
            session,
            tenant_id=isolated_tenants.tenant_a_id,
            lead_id=isolated_tenants.lead_a_id,
            outcome=outcome,
        )
        assert status == "enriched"
        row = session.scalars(
            select(Enrichment).where(Enrichment.lead_id == isolated_tenants.lead_a_id)
        ).one()
    assert row.provider == "tavily"
    assert row.data["raw_score"] == "0.42"
    assert row.data["score_kind"] == "search_relevance"
    assert row.confidence is None  # relevance is not correctness
    assert row.data["results"][0]["score"] == 0.42


def test_every_attempt_persists_a_row_with_its_credits(
    database: None, owner_engine, isolated_tenants
) -> None:
    """Regression for the replaced-attempts list: a miss must persist its own
    ``no_usable_data`` row and its credits — the walk's history, not just the
    last provider's."""
    outcome = ProviderOutcome(
        provider="hunter",
        usable=True,
        data={"email_finder": {"email": "jane@acme.test"}},
        confidence=0.9,
        raw_score="90",
        score_kind="email_correctness",
        credits_spent=1,
    )
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        status = run_enrichment(
            session,
            [_MissSpender(), _StubProvider(outcome)],
            tenant_id=isolated_tenants.tenant_b_id,
            lead_id=isolated_tenants.lead_b_id,
        )
        assert status == "enriched"
        rows = session.scalars(
            select(Enrichment)
            .where(Enrichment.lead_id == isolated_tenants.lead_b_id)
            .order_by(Enrichment.provider)
        ).all()
    assert [row.provider for row in rows] == ["apollo", "hunter"]
    assert rows[0].status == "no_usable_data"
    assert rows[0].data["credits_spent"] == 1  # the miss still spent a credit
    assert rows[1].status == "succeeded"
    assert rows[1].data["credits_spent"] == 1


def test_upsert_sums_the_cost_and_appends_history(
    database: None, owner_engine, isolated_tenants
) -> None:
    """The upsert merge: writing the same provider twice for one lead sums
    ``credits_spent`` and appends each attempt's record to ``data['attempts']``
    — one row per provider, full history inside it. (A second ``run_enrichment``
    would skip an already-attempted provider — the merge serves the writers that
    do land twice: the failure stamp, then the later run.)"""
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        repository = EnrichmentsRepository(session)
        repository.upsert(
            tenant_id=isolated_tenants.tenant_a_id,
            lead_id=isolated_tenants.lead_a_id,
            provider="apollo",
            status="no_usable_data",
            confidence=None,
            data={"credits_spent": 1, "attempts": [{"status": "no_usable_data"}]},
        )
        repository.upsert(
            tenant_id=isolated_tenants.tenant_a_id,
            lead_id=isolated_tenants.lead_a_id,
            provider="apollo",
            status="no_usable_data",
            confidence=None,
            data={"credits_spent": 1, "attempts": [{"status": "no_usable_data"}]},
        )
        row = session.scalars(
            select(Enrichment).where(
                Enrichment.lead_id == isolated_tenants.lead_a_id,
                Enrichment.provider == "apollo",
            )
        ).one()
        data = dict(row.data)
        session.rollback()  # the fixture's tenant delete cascades the row too
    assert data["credits_spent"] == 2  # summed, not replaced
    assert len(data["attempts"]) == 2
