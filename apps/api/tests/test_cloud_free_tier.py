"""The wire schema's compliance with strict-mode rules, and the shared HTTP retry rule.

Both exist because of the 2026-12-26 switch to cloud free tiers. The schema tests
pin what Groq's structured-outputs page documents ("All fields must be required and
objects must set additionalProperties: false"; a documented subset of keywords) so a
future edit cannot quietly reintroduce the schema Pydantic generated — which omitted
``flags`` from ``required`` and would have been rejected on the first live call.

The retry tests pin the blocking bug: both classifiers treated every 4xx as terminal,
so the free tier's most common response, 429, permanently failed a lead.
"""

from datetime import UTC, datetime, timedelta

import httpx
import openai
import pytest
from app.http_retry import (
    DEFAULT_RETRY_AFTER,
    MAX_RETRY_AFTER,
    is_retryable_status,
    retry_after,
    wait_before_retry,
)
from app.llm.client import is_retryable_llm_error
from app.providers.base import is_retryable_provider_error
from app.schemas.scoring import STRICT_WIRE_SCHEMA, ScoredOutput

# Every keyword the wire schema may use. Each is on Groq's documented supported
# list for strict mode. Anything outside this set is undocumented there.
_ALLOWED_KEYWORDS = frozenset(
    {"type", "properties", "required", "additionalProperties", "items", "enum"}
)


def _all_keys(
    node: object, seen: set[str] | None = None, *, under_properties: bool = False
) -> set[str]:
    """Every schema KEYWORD in the tree — but not property NAMES, which live under
    ``properties`` and are ours to choose (score, reasoning, flags)."""
    seen = seen if seen is not None else set()
    if isinstance(node, dict):
        for key, value in node.items():
            if not under_properties:
                seen.add(key)
            _all_keys(value, seen, under_properties=(key == "properties"))
    elif isinstance(node, list):
        for value in node:
            _all_keys(value, seen)
    return seen


def test_every_property_is_required() -> None:
    """Groq strict mode: 'All fields must be required'. This is exactly the rule
    Pydantic's generated schema broke — `flags` has a default, so it was omitted."""
    properties = set(STRICT_WIRE_SCHEMA["properties"])
    assert set(STRICT_WIRE_SCHEMA["required"]) == properties


def test_every_object_sets_additional_properties_false() -> None:
    """Groq strict mode: 'All objects must set additionalProperties: false'."""
    assert STRICT_WIRE_SCHEMA["additionalProperties"] is False


def test_only_documented_keywords_are_used() -> None:
    """No title, maxLength, maxItems, description — none are on Groq's list, and
    the page does not say whether they are rejected or ignored. Not sent at all."""
    assert _all_keys(STRICT_WIRE_SCHEMA) <= _ALLOWED_KEYWORDS


def test_pydantic_generated_schema_would_have_failed_strict_mode() -> None:
    """Documents WHY the wire schema is hand-written. If Pydantic ever emits a
    strict-valid schema, this test fails and the hand-written one can go."""
    generated = ScoredOutput.model_json_schema()
    assert set(generated["required"]) != set(generated["properties"])  # flags omitted
    assert _all_keys(generated) - _ALLOWED_KEYWORDS  # title, maxLength, maxItems…


def test_wire_schema_and_validation_agree_on_vocabulary() -> None:
    """The wire enum is derived from ScoreFlag, so the two cannot drift."""
    wire_enum = STRICT_WIRE_SCHEMA["properties"]["flags"]["items"]["enum"]
    assert wire_enum == ["prompt_injection", "instruction_like_language", "unscorable"]
    assert all(
        ScoredOutput.model_validate({"score": 1, "reasoning": "r", "flags": [f]})
        for f in wire_enum
    )


def test_wire_schema_permits_shape_that_validation_rejects() -> None:
    """The split is the point: the provider constrains SHAPE, we enforce VALUES.
    A score of 999 is shape-valid and value-invalid."""
    assert STRICT_WIRE_SCHEMA["properties"]["score"] == {"type": "integer"}
    with pytest.raises(ValueError):
        ScoredOutput.model_validate({"score": 999, "reasoning": "r", "flags": []})


# ---- the shared retry rule -----------------------------------------------------------


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_retryable_statuses(status: int) -> None:
    assert is_retryable_status(status) is True


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 422])
def test_terminal_statuses(status: int) -> None:
    assert is_retryable_status(status) is False


def _httpx_error(status: int, headers: dict[str, str] | None = None):
    request = httpx.Request("POST", "https://api.hunter.io/v2/email-finder")
    return httpx.HTTPStatusError(
        f"HTTP {status}",
        request=request,
        response=httpx.Response(status, headers=headers, request=request),
    )


def _llm_error(status: int, headers: dict[str, str] | None = None):
    import httpx2

    request = httpx2.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    return openai.APIStatusError(
        f"HTTP {status}",
        response=httpx2.Response(status, headers=headers, request=request),
        body=None,
    )


@pytest.mark.parametrize(
    "classifier,error",
    [(is_retryable_provider_error, _httpx_error), (is_retryable_llm_error, _llm_error)],
)
def test_both_classifiers_retry_a_429(classifier, error) -> None:
    """The blocking bug: 429 is 4xx and was treated as terminal by both."""
    assert classifier(error(429)) is True


@pytest.mark.parametrize(
    "classifier,error",
    [(is_retryable_provider_error, _httpx_error), (is_retryable_llm_error, _llm_error)],
)
def test_both_classifiers_retry_a_408(classifier, error) -> None:
    assert classifier(error(408)) is True


@pytest.mark.parametrize(
    "classifier,error",
    [(is_retryable_provider_error, _httpx_error), (is_retryable_llm_error, _llm_error)],
)
@pytest.mark.parametrize("status", [400, 401, 402, 403, 404])
def test_both_classifiers_treat_client_errors_as_terminal(
    classifier, error, status: int
) -> None:
    assert classifier(error(status)) is False


# ---- Retry-After ---------------------------------------------------------------------


def test_retry_after_reads_seconds() -> None:
    assert retry_after({"Retry-After": "120"}) == timedelta(seconds=120)


def test_retry_after_reads_an_http_date() -> None:
    when = (datetime.now(UTC) + timedelta(seconds=90)).strftime(
        "%a, %d %b %Y %H:%M:%S GMT"
    )
    wait = retry_after({"Retry-After": when})
    assert timedelta(seconds=80) < wait <= timedelta(seconds=91)


def test_retry_after_is_clamped() -> None:
    """One absurd header must not park a lead for a day."""
    assert retry_after({"Retry-After": "999999"}) == MAX_RETRY_AFTER


@pytest.mark.parametrize(
    "headers", [{}, {"Retry-After": "soon"}, {"Retry-After": "garbage"}]
)
def test_retry_after_falls_back_when_absent_or_unreadable(headers) -> None:
    """No header, or an unparseable one, still means wait — never retry at once."""
    assert retry_after(headers) == DEFAULT_RETRY_AFTER


@pytest.mark.parametrize("wrong", [None, "Retry-After: 120", 120, object()])
def test_retry_after_rejects_a_non_mapping_instead_of_defaulting(wrong) -> None:
    """A wrong argument must fail loudly. The first version duck-typed for `.get`
    and, handed a Response, silently returned the default — discarding the
    server's wait while looking exactly like 'no header was sent'."""
    with pytest.raises(TypeError):
        retry_after(wrong)


def test_wait_before_retry_finds_the_header_on_a_real_sdk_error() -> None:
    """The exception-taking helper reads exc.response.headers — the step both
    workers got wrong when they passed the Response object itself."""
    assert wait_before_retry(_llm_error(429, {"Retry-After": "120"})) == timedelta(
        seconds=120
    )
    assert wait_before_retry(_llm_error(429)) == DEFAULT_RETRY_AFTER


def test_wait_before_retry_handles_an_error_with_no_response() -> None:
    """Transport errors (timeouts, resets) carry no response: default wait."""
    assert wait_before_retry(TimeoutError("boom")) == DEFAULT_RETRY_AFTER


def test_wait_before_retry_follows_the_cause_of_a_wrapper() -> None:
    """The chain wraps "everyone was asked and failed" around the last
    provider's error. Reading only the outermost exception would drop the
    provider's Retry-After and silently wait 30 s instead of what it asked."""
    try:
        raise RuntimeError("everyone failed") from _llm_error(
            429, {"Retry-After": "120"}
        )
    except RuntimeError as wrapped:
        assert wait_before_retry(wrapped) == timedelta(seconds=120)


def test_wait_before_retry_prefers_the_wrappers_own_response() -> None:
    """The outermost response wins: a wrapper carrying its own headers is not
    overridden by what an older cause once asked for."""
    outer = _llm_error(503, {"Retry-After": "7"})
    outer.__cause__ = _llm_error(429, {"Retry-After": "120"})
    assert wait_before_retry(outer) == timedelta(seconds=7)


def test_retry_after_case_insensitive_and_zero() -> None:
    assert retry_after({"retry-after": "5"}) == timedelta(seconds=5)
    assert retry_after({"Retry-After": "0"}) == timedelta(0)
