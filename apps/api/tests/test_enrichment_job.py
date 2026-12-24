"""E-2 amendment + entry-blocker tests (2026-12-24): a run that raises must end
either in a terminal stamp on the lead or in a deliberate re-raise for Inngest
to retry — never in an unstamped lead. A retry must not re-bill a provider the
lead has already been through (B1: the natural key + the skip rule).

The tests drive ``_enrichment_job`` directly with plain dicts and attempt
numbers, so no Inngest context object is needed.
"""

import httpx
import pytest
from app.db.models import Enrichment, Lead
from app.schemas.enrichment import LeadFields, ProviderOutcome
from app.workers.functions.enrichment import _enrichment_job
from inngest import NonRetriableError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker


def _apollo_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.apollo.io/api/v1/people/match")
    response = httpx.Response(code, request=request)
    return httpx.HTTPStatusError(f"HTTP {code}", request=request, response=response)


def _hunter_error() -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://api.hunter.io/v2/email-finder")
    response = httpx.Response(503, request=request)
    return httpx.HTTPStatusError("HTTP 503", request=request, response=response)


class _Raiser:
    """A provider whose call raises (bad key, server down, ...) — no network."""

    name = "apollo"

    def __init__(self, exc: Exception, name: str = "apollo") -> None:
        self._exc = exc
        self.name = name

    def enrich(self, lead: LeadFields) -> ProviderOutcome | None:
        raise self._exc

    def credits_spent_last_call(self) -> int:
        return 0


class _CountedMiss:
    """A provider that misses (after a billed call) and counts its calls."""

    name = "apollo"

    def __init__(self) -> None:
        self.calls = 0

    def enrich(self, lead: LeadFields) -> None:
        self.calls += 1
        return None

    def credits_spent_last_call(self) -> int:
        return 1  # the match call was made and billed even though it missed


def _event_data(isolated_tenants) -> dict[str, str]:
    return {
        "tenant_id": str(isolated_tenants.tenant_a_id),
        "lead_id": str(isolated_tenants.lead_a_id),
    }


def _lead_and_rows(owner_engine, lead_id) -> tuple[str | None, list[tuple]]:
    """Read the lead's status and its enrichment rows through the admin role."""
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        lead = session.get(Lead, lead_id)
        rows = session.scalars(
            select(Enrichment).where(Enrichment.lead_id == lead_id)
        ).all()
        lead_status = str(lead.status) if lead is not None else None
        data = [
            (row.provider, row.status, row.error or "", dict(row.data or {}))
            for row in rows
        ]
    return lead_status, data


def test_final_attempt_stamps_terminal_with_reason(
    database: None, owner_engine, isolated_tenants
) -> None:
    """A retryable error on the last declared attempt stamps terminal, with the
    provider attributed and the reason recorded, then stops Inngest."""
    with pytest.raises(NonRetriableError):
        _enrichment_job(
            _event_data(isolated_tenants),
            attempt=2,  # final of the declared 3
            providers=[_Raiser(_apollo_error(500))],
        )
    lead_status, rows = _lead_and_rows(owner_engine, isolated_tenants.lead_a_id)
    assert lead_status == "enrichment_failed"
    assert rows[0][0] == "apollo"  # attributed from the failed request's URL
    assert rows[0][1] == "error"
    assert "HTTPStatusError" in rows[0][2]  # the reason, recorded
    assert rows[0][3]["retryable"] is True


def test_4xx_stamps_terminal_immediately(
    database: None, owner_engine, isolated_tenants
) -> None:
    """A bad key must not be retried: attempt 0 stamps terminal and raises
    NonRetriableError so Inngest stops — no attempt arithmetic involved."""
    with pytest.raises(NonRetriableError):
        _enrichment_job(
            _event_data(isolated_tenants),
            attempt=0,
            providers=[_Raiser(_apollo_error(401))],
        )
    lead_status, rows = _lead_and_rows(owner_engine, isolated_tenants.lead_a_id)
    assert lead_status == "enrichment_failed"
    assert rows[0][3]["retryable"] is False


def test_retryable_5xx_re_raises_on_a_non_final_attempt(
    database: None, owner_engine, isolated_tenants
) -> None:
    """A 5xx early in the run is re-raised for Inngest to retry — nothing
    terminal is written yet; the lead sits in ``enriching`` until either a
    later attempt succeeds or the sweeper re-drives it."""
    with pytest.raises(httpx.HTTPStatusError):
        _enrichment_job(
            _event_data(isolated_tenants),
            attempt=0,
            providers=[_Raiser(_apollo_error(500))],
        )
    lead_status, rows = _lead_and_rows(owner_engine, isolated_tenants.lead_a_id)
    assert rows == []  # nothing terminal yet
    assert lead_status == "enriching"  # the hold status the sweeper recovers


def test_retry_never_re_bills_a_completed_provider(
    database: None, owner_engine, isolated_tenants
) -> None:
    """B1: the waterfall re-runs on retry, but a provider with a completed
    attempt row is skipped — its call count stays 1 and it owns exactly one row
    (the natural key backs this in the database)."""
    first_apollo = _CountedMiss()
    with pytest.raises(httpx.HTTPStatusError):  # hunter's 503, non-final attempt
        _enrichment_job(
            _event_data(isolated_tenants),
            attempt=0,
            providers=[first_apollo, _Raiser(_hunter_error(), name="hunter")],
        )
    # The retry: Inngest re-invokes the function, so the providers are rebuilt.
    second_apollo = _CountedMiss()
    with pytest.raises(httpx.HTTPStatusError):
        _enrichment_job(
            _event_data(isolated_tenants),
            attempt=1,
            providers=[second_apollo, _Raiser(_hunter_error(), name="hunter")],
        )
    assert first_apollo.calls == 1  # the original run's only call
    assert second_apollo.calls == 0  # the retry skipped the attempted provider
    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        apollo_rows = session.scalars(
            select(Enrichment).where(
                Enrichment.lead_id == isolated_tenants.lead_a_id,
                Enrichment.provider == "apollo",
            )
        ).all()
    assert len(apollo_rows) == 1  # one attempt row, not one per run
    assert apollo_rows[0].status == "no_usable_data"
    assert apollo_rows[0].data["credits_spent"] == 1


def test_error_then_success_accumulates_cost_and_keeps_history(
    database: None, owner_engine, isolated_tenants
) -> None:
    """The 2026-12-24 follow-up: a second attempt must not erase the first.
    An error stamp followed by a successful run keeps the accumulated cost and
    the whole history in the single natural-key row."""
    from app.config import get_settings
    from app.services.enrichment import run_enrichment
    from app.workers.functions.enrichment import stamp_enrichment_failure

    stamp_enrichment_failure(
        get_settings(),
        isolated_tenants.tenant_a_id,
        isolated_tenants.lead_a_id,
        _apollo_error(500),
        retryable=True,
    )

    class _ApolloSuccess:
        name = "apollo"

        def enrich(self, lead: LeadFields) -> ProviderOutcome:
            return ProviderOutcome(
                provider="apollo",
                usable=True,
                data={"person": {"email": "j@acme.test"}},
                confidence=1.0,
                raw_score="high",
                score_kind="match_confidence",
                credits_spent=1,
            )

        def credits_spent_last_call(self) -> int:
            return 1

    factory = sessionmaker(bind=owner_engine, expire_on_commit=False)
    with factory() as session:
        status = run_enrichment(
            session,
            [_ApolloSuccess()],
            tenant_id=isolated_tenants.tenant_a_id,
            lead_id=isolated_tenants.lead_a_id,
        )
        assert status == "enriched"
        row = session.scalars(
            select(Enrichment).where(
                Enrichment.lead_id == isolated_tenants.lead_a_id,
                Enrichment.provider == "apollo",
            )
        ).one()
    assert row.status == "succeeded"  # latest wins
    assert row.error is None  # the column clears; the history keeps the reason
    assert row.data["credits_spent"] == 1  # 0 (the failed call) + 1 (this one)
    attempts = row.data["attempts"]
    assert len(attempts) == 2
    assert attempts[0]["status"] == "error"
    assert "HTTPStatusError" in attempts[0]["error"]  # the first attempt's reason
    assert attempts[1]["status"] == "succeeded"
