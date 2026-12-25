"""The LLM output contract for intent scoring (decision P7-3, amended).

The schema is the defense, not a nicety: the model's free text never reaches
routing. ``score`` is bounded, ``reasoning`` is capped, and ``flags`` is a
closed allowlist — valid JSON cannot smuggle extra keys, out-of-range scores,
or unlisted vocabulary downstream. Routing (Phase 8) stays deterministic rules;
LLM prose never drives a decision.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# The only vocabulary a score may carry. The LLM is told this list in the prompt;
# anything outside it fails validation and burns the retry.
ScoreFlag = Literal[
    "prompt_injection",  # the model saw instruction-shaped content in the lead
    "instruction_like_language",  # OUR heuristic pre-scan flagged the payload
    "unscorable",  # the lead lacks the minimum fields to score meaningfully
]


class ScoredOutput(BaseModel):
    """One parsed LLM response. ``extra='forbid'`` makes an unknown key a
    validation error instead of a silent pass-through."""

    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=0, le=100)
    reasoning: str = Field(max_length=2000)
    flags: list[ScoreFlag] = Field(default_factory=list, max_length=8)
