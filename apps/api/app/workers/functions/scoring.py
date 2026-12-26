"""The scoring function: one ``lead/enriched`` event → walk → persisted score
(decision P7-6; the plan's "enriched lead triggers scoring").

    The E-2 pattern, applied to scoring (P7-7): retries are declared here on the
function (``retries=SCORING_RETRIES``), errors are classified — a terminal HTTP
status (400/401/402/403/404) or a double schema violation is permanent and stamps
the lead terminal immediately; 429, 408, 5xx and connection failures re-raise for
Inngest until the final declared attempt, then stamp. A spent daily budget is
neither (2026-12-26): the lead is put back and a fresh run is scheduled for when
the budget returns. A dead process cannot stamp, which the sweeper/outbox
decision records as a Phase 8/12 item (P7-6). No catch here fabricates a
score: the terminal stamp is a scoring_results row with ``error`` set and
``score`` NULL.
"""

import uuid
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog
from inngest import ContextSync, NonRetriableError, RetryAfterError, TriggerEvent

from app.agents.scoring_agent import PROMPT_VERSION
from app.config import Settings, get_settings
from app.db.dependencies import open_session
from app.db.models import Lead, LeadStatus, ScoringResult
from app.http_retry import wait_before_retry
from app.llm.budget import BudgetStoreError
from app.llm.chain import (
    ChainLlmClient,
    NoProviderConfigured,
    ProvidersExhausted,
    ProvidersFailed,
    build_chain,
)
from app.llm.client import LlmClient, is_retryable_llm_error
from app.security.tenant_isolation import set_current_tenant
from app.services.scoring import run_scoring
from app.workers.inngest import (
    EVENT_LEAD_ENRICHED,
    inngest_client,
    send_lead_enriched_at,
)

logger = structlog.get_logger(__name__)

# Declared on the function below — the Inngest server owns the retry count.
SCORING_RETRIES = 3

# Retryable by what they MEAN, before any HTTP status is consulted:
# ProvidersFailed — everyone was asked, none answered, so transient by
# construction (the chain raises terminal statuses at once and never folds them
# in); BudgetStoreError — the count could not be read, so nothing was sent. An
# infrastructure hiccup is not a broken lead.
RETRYABLE_CHAIN_ERRORS = (ProvidersFailed, BudgetStoreError)


def stamp_scoring_failure(
    settings: Settings,
    tenant_id: UUID,
    lead_id: UUID,
    exc: BaseException,
    *,
    retryable: bool,
) -> str:
    """Terminal stamp for a dead scoring run: lead → ``scoring_failed`` plus a
    scoring_results row with the reason in ``error`` and ``score`` NULL. Opens
    its own session — the caller's is dead by the time the exception surfaces."""
    with open_session(settings) as session:
        set_current_tenant(session, tenant_id)
        lead = session.get(Lead, lead_id)
        if lead is None:
            logger.error("scoring stamp skipped; lead missing", lead_id=str(lead_id))
            return "lead_missing"
        lead.status = LeadStatus.SCORING_FAILED
        session.add(
            ScoringResult(
                tenant_id=tenant_id,
                lead_id=lead_id,
                score=None,
                reasoning=None,
                flags=[],
                # A terminal stamp is a run where NO model answered — recording a
                # model name here would claim one did. The reason is in `error`.
                model="none",
                prompt_version=PROMPT_VERSION,
                error=f"{type(exc).__name__}: {exc}",
            )
        )
        session.commit()
    logger.info(
        "scoring stamped terminal",
        lead_id=str(lead_id),
        retryable=retryable,
        error=type(exc).__name__,
    )
    return str(LeadStatus.SCORING_FAILED)


def _scoring_job(
    event_data: dict[str, Any],
    *,
    attempt: int,
    llm: LlmClient | None = None,
    retries: int = SCORING_RETRIES,
) -> str:
    """The job body, split from the Inngest wrapper so tests can drive it with
    plain dicts and attempt numbers (no SDK context objects, no live LLM)."""
    tenant_id = uuid.UUID(str(event_data["tenant_id"]))
    lead_id = uuid.UUID(str(event_data["lead_id"]))
    settings = get_settings()
    client: LlmClient = (
        llm if llm is not None else ChainLlmClient(build_chain(settings))
    )
    try:
        with open_session(settings) as session:
            return run_scoring(session, client, tenant_id, lead_id)
    except ProvidersExhausted as exc:
        # The budget is spent (or every circuit is open). This is RETRY-LATER,
        # never terminal: a lead that meets the day's cap is not broken, it is
        # early. Stamping it here recreated the 429 bug one level up — a daily
        # cap would permanently fail leads (found 2026-12-26, before live).
        #
        # It cannot be a RetryAfterError: that sets WHEN the next attempt runs
        # but adds none ("does not add attempts", Inngest docs), so on the last
        # attempt it would fail the run and strand the lead. Instead the event is
        # re-emitted with a future timestamp, which starts a FRESH run — with a
        # full attempt budget — at the moment the budget returns.
        #
        # ONLY this outcome waits for a known moment. Providers that were asked
        # and failed raise ProvidersFailed instead and take the ordinary retry
        # path below — routing them here once deferred a lead to midnight because
        # both providers returned a 503 (found 2026-12-26, before live).
        return _reschedule_scoring(settings, tenant_id, lead_id, exc.retry_at, exc)
    except NoProviderConfigured as exc:
        # Nobody is set up. Waiting cannot install a key: genuinely terminal,
        # and a configuration error rather than a lead that is early.
        stamp_scoring_failure(settings, tenant_id, lead_id, exc, retryable=False)
        raise NonRetriableError(
            f"scoring failed ({type(exc).__name__}); no LLM provider is configured"
        ) from exc
    except Exception as exc:
        # Retryable is decided by what the error MEANS: the shared HTTP rule for
        # an SDK status/connection error, RETRYABLE_CHAIN_ERRORS for the rest.
        known_transient = isinstance(exc, RETRYABLE_CHAIN_ERRORS)
        retryable = known_transient or is_retryable_llm_error(exc)
        if retryable and attempt + 1 < retries:
            logger.warning(
                "scoring failed retryably; re-raising for Inngest",
                lead_id=str(lead_id),
                attempt=attempt,
                error=f"{type(exc).__name__}: {exc}",
            )
            # Honour Retry-After (MDN: it "indicates how long a client should wait
            # before making the request again"). A bare re-raise would retry on
            # Inngest's default schedule and burn an attempt against a limit that
            # is still in force. RetryAfterError hands the wait to Inngest, which
            # schedules the retry instead of sleeping a worker. A failure with no
            # response anywhere in its cause chain — an empty reply, an unreadable
            # counter — gets the default wait.
            wait = wait_before_retry(exc)
            raise RetryAfterError(
                f"scoring retryable ({type(exc).__name__}); waiting {wait}",
                retry_after=wait,
            ) from exc
        # The last declared attempt. One case still has a future: the fallback is
        # down but the primary's budget returns at a known time. Stamping here
        # would let the fallback's outage turn the daily cap into a permanent
        # failure, so the lead waits for that moment instead.
        if isinstance(exc, ProvidersFailed) and exc.retry_at is not None:
            return _reschedule_scoring(settings, tenant_id, lead_id, exc.retry_at, exc)
        stamp_scoring_failure(settings, tenant_id, lead_id, exc, retryable=retryable)
        raise NonRetriableError(
            f"scoring failed ({type(exc).__name__}); lead stamped terminal"
        ) from exc


def _reschedule_scoring(
    settings: Settings,
    tenant_id: UUID,
    lead_id: UUID,
    when: datetime,
    exc: Exception,
) -> str:
    """Put a budget-blocked lead back in the queue for ``when``, and record why.

    The lead returns to ``enriched`` — the state that means "ready to score" —
    rather than staying in ``scoring``: nothing is scoring it now, and the
    status should say so; the future run re-enters ``scoring`` on its own. (No
    sweep either way: the re-drive sweeper covers only ``received`` and
    ``enriching``, so this deferral rests entirely on the event sent below.)
    The reason is kept on a scoring_results row so the wait is visible, with no
    score claimed.
    """
    reason = f"{type(exc).__name__}: {exc}"
    with open_session(settings) as session:
        set_current_tenant(session, tenant_id)
        lead = session.get(Lead, lead_id)
        if lead is None:
            logger.error(
                "scoring reschedule skipped; lead missing", lead_id=str(lead_id)
            )
            return "lead_missing"
        lead.status = LeadStatus.ENRICHED
        session.add(
            ScoringResult(
                tenant_id=tenant_id,
                lead_id=lead_id,
                score=None,
                reasoning=None,
                flags=[],
                model="none",
                prompt_version=PROMPT_VERSION,
                error=reason,
            )
        )
        session.commit()
    # AFTER the commit: if this send fails the run fails and Inngest retries it,
    # so the reschedule is attempted again rather than silently dropped.
    send_lead_enriched_at(lead_id, tenant_id, when)
    logger.warning(
        "scoring deferred; budget returns later",
        lead_id=str(lead_id),
        at=when.isoformat(),
        reason=reason,
    )
    return str(LeadStatus.ENRICHED)


@inngest_client.create_function(
    fn_id="score-lead",
    trigger=TriggerEvent(event=EVENT_LEAD_ENRICHED),
    retries=SCORING_RETRIES,
)
def score_lead(ctx: ContextSync) -> str:
    """Score the lead named in the event (Phase 7 done-when), stamping the lead
    terminal when the run dies (E-2 applied to scoring)."""
    status = _scoring_job(dict(ctx.event.data), attempt=ctx.attempt)
    logger.info("scoring function finished", status=status)
    return status
