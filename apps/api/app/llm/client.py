"""The OpenAI-compatible LLM client (decision P7-1/P7-8, amended 2026-12-25).

Any server that speaks ``/v1/chat/completions``: local Ollama by default, cloud
endpoints by swapping ``llm_base_url``/``llm_api_key`` in the environment. The
SDK moved to httpx2 (its migration doc) — so tests inject
``httpx2.Client(transport=httpx2.MockTransport(...))`` and ``max_retries=0``:
the graph's retry-once is the ONLY retry layer, never the SDK's. The legacy
``cast(Any, httpx.Client())`` hatch is banned (the SDK marks it
"may be discontinued"; it also breaks mypy strict).

Temperature stays 0 (recorded 2026-12-25): scoring must be reproducible for
Phase 10's regression harness. ``response_format`` json_schema is sent when the
backend supports structured outputs — Ollama local does, Ollama cloud does not
(official docs): there the prompt-only contract plus Pydantic validation is the
primary defense.
"""

from typing import Protocol

import httpx2
import openai
from openai import OpenAI
from openai.types.chat import (
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
)

from app.config import Settings
from app.schemas.scoring import ScoredOutput


class LlmClient(Protocol):
    """What the scoring agent needs from any LLM backend — the model's name
    (stored with every score for Phase 10) plus one completion method."""

    model_name: str

    def complete(self, system: str, user: str) -> str:
        """Return the model's raw text for one exchange."""
        ...


def is_retryable_llm_error(exc: BaseException) -> bool:
    """Classify a failed scoring run for the E-2 pattern: 4xx (bad key, bad
    request) is permanent; connection errors and timeouts may succeed on a
    later attempt; the SDK's own retries are disabled, so this is the worker's
    decision. Anything else (a bug) is permanent."""
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code >= 500
    if isinstance(exc, openai.APIConnectionError):  # includes APITimeoutError
        return True
    return False


class OpenAiCompatClient:
    """The real client. Callables raise for transport/API errors — the worker
    classifies them (E-2), the agent handles schema violations separately."""

    def __init__(self, settings: Settings, http_client: httpx2.Client | None = None):
        self.model_name = settings.llm_model
        self._temperature = settings.llm_temperature
        self._json_schema = settings.llm_json_schema_response_format
        self._client = OpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            max_retries=0,  # the graph owns retries (P7-8 amended)
            http_client=http_client,
        )

    def complete(self, system: str, user: str) -> str:
        """One chat exchange; returns the raw message text (empty string when
        the model answered nothing)."""
        messages: list[ChatCompletionMessageParam] = [
            ChatCompletionSystemMessageParam(role="system", content=system),
            ChatCompletionUserMessageParam(role="user", content=user),
        ]
        if self._json_schema:
            completion = self._client.chat.completions.create(
                model=self.model_name,
                temperature=self._temperature,
                messages=messages,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "scored_output",
                        "strict": True,
                        "schema": ScoredOutput.model_json_schema(),
                    },
                },
            )
        else:
            completion = self._client.chat.completions.create(
                model=self.model_name,
                temperature=self._temperature,
                messages=messages,
            )
        return completion.choices[0].message.content or ""


def parse_score(raw: str) -> ScoredOutput:
    """Validate the model's text against the bounded schema. Raises
    ``ValidationError`` — the agent's retry-once handles it."""
    return ScoredOutput.model_validate_json(raw)
