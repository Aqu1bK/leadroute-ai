"""HTTP failure classification, shared by every outbound client (2026-12-26).

One function, so the enrichment providers and the LLM client cannot drift apart —
they did once: both treated ``>= 500`` as the only retryable class, which made a
429 on a free-tier LLM permanently fail a lead.

The classification is about what a REPEAT of the same request can achieve, not
about the status code's numeric class:

- **Retryable** — the same request may succeed later: 5xx, ``429`` (rate limited;
  the server is asking the client to slow down, per MDN), and ``408`` (the server
  timed out waiting).
- **Terminal** — the same request would fail identically: ``400`` (malformed),
  ``401``/``403`` (bad key, forbidden), ``402`` (billing — OpenRouter returns it
  when an account balance goes negative), ``404`` (no such model or route).

``429`` carries ``Retry-After`` (seconds, or an HTTP date) telling the client how
long to wait; :func:`retry_after` reads it so the caller can honour it instead of
guessing. Anything unrecognised is terminal — a failure mode that retries forever
is worse than one that stops and is looked at.
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

# 4xx codes where a repeat of the same request can still succeed.
RETRYABLE_4XX: frozenset[int] = frozenset({408, 429})
TERMINAL_STATUSES: frozenset[int] = frozenset({400, 401, 402, 403, 404})

# A missing or unreadable Retry-After still means "wait" — never retry at once.
DEFAULT_RETRY_AFTER = timedelta(seconds=30)
# Cap an absurd server-suggested wait so one bad header cannot park a lead for a day.
MAX_RETRY_AFTER = timedelta(minutes=15)


def is_retryable_status(status_code: int) -> bool:
    """Whether repeating the same request later can plausibly succeed:
    5xx, plus 429 (rate limited) and 408 (server timed out waiting)."""
    return status_code >= 500 or status_code in RETRYABLE_4XX


def retry_after(headers: object) -> timedelta:
    """The server's suggested wait from a ``Retry-After`` header, clamped.

    ``headers`` is a mapping (pass ``response.headers``). Accepts seconds
    (``Retry-After: 120``) or an HTTP-date. Falls back to
    :data:`DEFAULT_RETRY_AFTER` when the header is absent or unparseable, and
    clamps to :data:`MAX_RETRY_AFTER`.

    A non-mapping argument raises ``TypeError`` rather than falling back: the
    first version duck-typed for ``.get``, was handed a ``Response`` instead of
    its headers, and silently returned the default — discarding the server's
    wait while looking exactly like "no header was sent" (caught 2026-12-26).
    """
    if not isinstance(headers, Mapping):
        raise TypeError(
            "retry_after expects a header mapping (response.headers), "
            f"got {type(headers).__name__}"
        )
    # HTTP header names are case-insensitive (RFC 9110 §5.1). httpx.Headers and
    # OpenRouter's `x-ratelimit-*` conventions differ in casing, and a plain dict
    # from a test is case-sensitive — so look the name up case-insensitively here.
    raw = next(
        (value for key, value in headers.items() if key.lower() == "retry-after"),
        None,
    )
    if raw is None:
        return DEFAULT_RETRY_AFTER
    try:
        seconds = float(str(raw).strip())
    except ValueError:
        try:
            when = parsedate_to_datetime(str(raw).strip())
        except (TypeError, ValueError):
            return DEFAULT_RETRY_AFTER
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    if seconds <= 0:
        return timedelta(0)
    return min(timedelta(seconds=seconds), MAX_RETRY_AFTER)


def wait_before_retry(exc: BaseException) -> timedelta:
    """The wait to schedule before retrying ``exc``: the server's ``Retry-After``
    when it sent one, else :data:`DEFAULT_RETRY_AFTER`.

    Takes the exception itself, so no caller has to remember that the headers
    live on ``exc.response.headers`` — both workers once passed the Response
    object and silently lost the header. Transport errors carry no response and
    simply get the default.

    A wrapper follows its cause: an exception raised ``from`` a provider's error
    waits as long as that provider asked. The chain's "everyone was asked and
    failed" error carries the last provider's error this way — reading only the
    outermost exception would drop the header and silently fall back to 30 s.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        response = getattr(current, "response", None)
        headers = getattr(response, "headers", None)
        if isinstance(headers, Mapping):
            return retry_after(headers)
        current = current.__cause__
    return DEFAULT_RETRY_AFTER
