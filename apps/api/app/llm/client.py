"""What the scoring agent needs from an LLM backend (decision P7-1/P7-8).

This module holds the pieces every backend shares — the :class:`LlmClient`
protocol, the response parser, and the failure classifier. The backends
themselves live in :mod:`app.llm.chain`: Groq primary, OpenRouter fallback, each
an OpenAI-compatible server. There was once a single-provider client here; it
was removed when the chain arrived so there would not be two implementations
of "call an LLM" to drift apart.

The SDK moved to httpx2 (its migration doc) — tests inject
``httpx2.Client(transport=httpx2.MockTransport(...))`` and build clients with
``max_retries=0``: the graph's retry-once and the worker's retry are the only
retry layers, never the SDK's. The legacy ``cast(Any, httpx.Client())`` hatch is
banned (the SDK marks it "may be discontinued"; it also breaks mypy strict).
"""

from typing import Protocol

import openai

from app.http_retry import is_retryable_status
from app.schemas.scoring import ScoredOutput


class LlmClient(Protocol):
    """What the scoring agent needs from any LLM backend — the model's name
    (stored with every score for Phase 10) plus one completion method.

    ``model_name`` is declared as a read-only property: a backend may compute it
    (the provider chain reports WHO answered, which is only known after the
    call), and a plain attribute on a Protocol would reject that.
    """

    @property
    def model_name(self) -> str:
        """The model that answered — for the score row (Phase 10 keys on it)."""
        ...

    def complete(self, system: str, user: str) -> str:
        """Return the model's raw text for one exchange."""
        ...


def is_retryable_llm_error(exc: BaseException) -> bool:
    """Classify a failed scoring run (E-2 pattern, corrected 2026-12-26).

    The HTTP rule lives in :mod:`app.http_retry`, shared with the enrichment
    classifier: 5xx, 429 and 408 are retryable; 400/401/402/403/404 are terminal.
    Connection errors and timeouts are retryable. Until 2026-12-26 this treated
    every 4xx as terminal, so the first free-tier rate limit stamped a lead
    ``scoring_failed`` for good.
    """
    if isinstance(exc, openai.APIStatusError):
        return is_retryable_status(exc.status_code)
    if isinstance(exc, openai.APIConnectionError):  # includes APITimeoutError
        return True
    return False


def parse_score(raw: str) -> ScoredOutput:
    """Validate the model's text against the bounded schema. Raises
    ``ValidationError`` — the agent's retry-once handles it."""
    return ScoredOutput.model_validate_json(raw)
