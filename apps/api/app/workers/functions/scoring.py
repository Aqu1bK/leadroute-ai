"""The scoring function: one ``lead/enriched`` event → walk → persisted score
(decision P7-6; the plan's "enriched lead triggers scoring").

The E-2 pattern, applied to scoring (P7-7): retries are declared here on the
function (``retries=SCORING_RETRIES``), errors are classified — an LLM 4xx or a
double schema violation is permanent and stamps the lead terminal immediately,
connection failures and 5xx re-raise for Inngest until the final declared
attempt, then stamp. A dead process cannot stamp, which the sweeper/outbox
decision records as a Phase 8/12 item (P7-6). No catch here fabricates a
score: the terminal stamp is a scoring_results row with ``error`` set and
``score`` NULL.
"""

import uuid
from typing import Any
from uuid import UUID

import structlog
from inngest import ContextSync, NonRetriableError, RetryAfterError, TriggerEvent

from app.agents.scoring_agent import PROMPT_VERSION
from app.config import Settings, get_settings
from app.db.dependencies import open_session
from app.db.models import Lead, LeadStatus, ScoringResult
from app.http_retry import wait_before_retry
from app.llm.chain import ChainLlmClient, ProvidersExhausted, build_chain
from app.llm.client import LlmClient, is_retryable_llm_error
from app.security.tenant_isolation import set_current_tenant
from app.services.scoring import run_scoring
from app.workers.inngest import EVENT_LEAD_ENRICHED, inngest_client

logger = structlog.get_logger(__name__)

# Declared on the function below — the Inngest server owns the retry count.
SCORING_RETRIES = 3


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
    except Exception as exc:
        retryable = is_retryable_llm_error(exc) or isinstance(exc, ProvidersExhausted)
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
            # schedules the retry instead of sleeping a worker. An exhausted
            # chain carries no single header, so it gets the default wait.
            wait = wait_before_retry(exc)
            raise RetryAfterError(
                f"scoring retryable ({type(exc).__name__}); waiting {wait}",
                retry_after=wait,
            ) from exc
        stamp_scoring_failure(settings, tenant_id, lead_id, exc, retryable=retryable)
        raise NonRetriableError(
            f"scoring failed ({type(exc).__name__}); lead stamped terminal"
        ) from exc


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
