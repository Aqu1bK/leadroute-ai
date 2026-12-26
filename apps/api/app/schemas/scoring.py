"""The LLM output contract for intent scoring (decision P7-3, amended).

Two contracts live here, and they are deliberately not the same object:

- :class:`ScoredOutput` — what WE validate the model's reply against. This is the
  defense: ``score`` bounded, ``reasoning`` capped, ``flags`` a closed allowlist,
  ``extra='forbid'``. The model's free text never reaches routing.
- :data:`STRICT_WIRE_SCHEMA` — what we SEND the provider. Strict-mode providers
  (Groq) accept only a subset of JSON Schema and require every property in
  ``required`` with ``additionalProperties: false``; Pydantic's generated schema
  violated the first rule (``flags`` has a default, so it was omitted from
  ``required``) and carried keywords the provider does not document
  (``title``, ``maxLength``, ``maxItems``). It is hand-written so every keyword in
  it is on the provider's documented list — nothing more.

The split is what makes the bounds real: the provider constrains *shape*, we
enforce *values*. A model can return ``score: 999`` and pass the wire schema; it
fails :class:`ScoredOutput` and burns the retry.
"""

from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

# The only vocabulary a score may carry — the single definition. The wire schema
# below derives its enum from it (get_args), so the two cannot drift. The LLM is
# told this list in the prompt; anything outside it fails validation and burns
# the retry.
ScoreFlag = Literal[
    "prompt_injection",  # the model saw instruction-shaped content in the lead
    "instruction_like_language",  # OUR heuristic pre-scan flagged the payload
    "unscorable",  # the lead lacks the minimum fields to score meaningfully
]
_FLAG_VOCABULARY: tuple[str, ...] = get_args(ScoreFlag)

# Sent to the provider. Keywords used — type, properties, required,
# additionalProperties, items, enum — are each on Groq's documented supported
# list for strict mode (console.groq.com/docs/structured-outputs, read
# 2026-12-26). Every property is required, per the same page: "All fields must
# be required and objects must set additionalProperties: false".
STRICT_WIRE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "reasoning": {"type": "string"},
        "flags": {
            "type": "array",
            "items": {"type": "string", "enum": list(_FLAG_VOCABULARY)},
        },
    },
    "required": ["score", "reasoning", "flags"],
    "additionalProperties": False,
}


class ScoredOutput(BaseModel):
    """One parsed LLM response. ``extra='forbid'`` makes an unknown key a
    validation error instead of a silent pass-through."""

    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=0, le=100)
    reasoning: str = Field(max_length=2000)
    # Not required on the wire's terms only: the model MUST send it (strict mode),
    # but we still accept its absence gracefully — an omitted list means none.
    flags: list[ScoreFlag] = Field(default_factory=list, max_length=8)
