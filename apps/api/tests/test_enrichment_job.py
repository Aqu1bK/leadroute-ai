"""E-2 amendment tests (2026-12-24): a run that raises must end either in a
terminal stamp on the lead or in a deliberate re-raise for Inngest to retry —
never in an unstamped lead.

The tests drive ``_enrichment_job`` directly with plain dicts and attempt
numbers, so no Inngest context object is needed.
"""

import httpx
import pytest
from app.db.models import Enrichment, Lead
from app.schemas.enrichment import LeadFields, ProviderOutcome
from app.workers.functions.enrichment import _enrichment_job
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker


def _apollo_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.apollo.io/api/v1/people/match")
    response = httpx.Response(code, request=request)
    return httpx.HTTPStatusError(f"HTTP {code}", request=request, response=response)


class _Raiser:
    """A provider whose call raises (bad key, server down, ...) — no network."""

    name = "apollo"

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def enrich(self, lead: LeadFields) -> ProviderOutcome | None:
        raise self._exc

    def credits_spent_last_call(self) -> int:
        return 0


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
    """A retryable error on the last attempt stamps terminal, with the provider
    attributed and the reason recorded."""
    status = _enrichment_job(
        _event_data(isolated_tenants),
        attempt=2,  # final of the default 3
        providers=[_Raiser(_apollo_error(500))],
    )
    assert status == "enrichment_failed"
    lead_status, rows = _lead_and_rows(owner_engine, isolated_tenants.lead_a_id)
    assert lead_status == "enrichment_failed"
    assert rows[0][0] == "apollo"  # attributed from the failed request's URL
    assert rows[0][1] == "error"
    assert "HTTPStatusError" in rows[0][2]  # the reason, recorded
    assert rows[0][3]["retryable"] is True


def test_4xx_stamps_terminal_immediately(
    database: None, owner_engine, isolated_tenants
) -> None:
    """A bad key must not be retried: attempt 0 stamps terminal and the function
    ends successfully — no re-raise."""
    status = _enrichment_job(
        _event_data(isolated_tenants),
        attempt=0,
        providers=[_Raiser(_apollo_error(401))],
    )
    assert status == "enrichment_failed"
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
