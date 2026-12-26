"""The intent-scoring agent as a LangGraph state machine (decision P7-2).

One LLM call, one validation, ONE retry on schema violation (the plan's "retry
once on schema violation" — P7-8 amended: the SDK's own retries are disabled, so
this graph is the only retry layer). The retry feeds the validation error back
into the prompt. The heuristic pre-scan (P7-5 amended) is a signal that appends
a flag; it never gates the run — a flagged lead still gets scored. Two
consecutive violations end the walk with ``output=None`` and the last validation
error recorded: the service stamps the lead terminal (E-2 pattern).
"""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from app.llm.client import LlmClient, parse_score
from app.schemas.scoring import ScoredOutput
from app.security.prompt_guards import (
    build_lead_block,
    build_scoring_prompt,
    scan_for_instruction_language,
)

# Bumped on any prompt change; stored with every score (Phase 10 regresses on it).
# p7.2: the reasoning field is asked to be brief (under 300 characters) instead
# of "max 2000" — see REASONING_TARGET_CHARS in app.security.prompt_guards.
PROMPT_VERSION = "p7.2"


class ScoringState(TypedDict):
    """The scoring walk's working state, threaded through every node.

    ``attempts`` is per-run, exactly like the enrichment waterfall's (B3): the
    service initializes it to 0 per invoke and an Inngest retry re-invokes from
    scratch — failed-attempt state never leaks across retries.
    """

    persona: str
    lead_json: str
    system_prompt: str
    lead_block: str
    raw: str | None
    output: ScoredOutput | None
    attempts: int
    error: str | None


def build_scoring_graph(llm: LlmClient) -> Any:
    """Compile the scoring walk: prompt → call → validate → (violation? retry
    once with the error fed back) → END."""
    graph = StateGraph(ScoringState)

    def build_prompt(state: ScoringState) -> dict[str, Any]:
        return {
            "system_prompt": build_scoring_prompt(state["persona"], state["lead_json"]),
            "lead_block": build_lead_block(state["lead_json"]),
        }

    def call_llm(state: ScoringState) -> dict[str, Any]:
        user_block = state["lead_block"]
        error = state.get("error")
        if error:
            user_block += (
                f"\nYour previous reply failed validation: {error}. "
                "Return ONLY a JSON object matching the schema."
            )
        raw = llm.complete(state["system_prompt"], user_block)
        return {"raw": raw, "attempts": state["attempts"] + 1}

    def validate(state: ScoringState) -> dict[str, Any]:
        raw = state.get("raw") or ""
        try:
            output = parse_score(raw)
        except ValidationError as exc:
            return {
                "output": None,
                "error": f"schema violation: {exc.error_count()} invalid field(s)",
            }
        # The heuristic pre-scan is OUR deterministic signal (P7-5 amended): it
        # appends an allowlisted flag — it never gates the score.
        if scan_for_instruction_language(state["lead_json"]):
            output.flags.append("instruction_like_language")
        return {"output": output, "error": None}

    def route(state: ScoringState) -> str:
        if state.get("output") is not None:
            return END
        if state["attempts"] >= 2:  # the plan's retry-once, spent
            return END
        return "call_llm"

    graph.add_node("build_prompt", build_prompt)
    graph.add_node("call_llm", call_llm)
    graph.add_node("validate", validate)
    graph.add_edge(START, "build_prompt")
    graph.add_edge("build_prompt", "call_llm")
    graph.add_edge("call_llm", "validate")
    graph.add_conditional_edges("validate", route, ["call_llm", END])
    return graph.compile()


def run_scoring_walk(
    llm: LlmClient, persona: str | None, lead_json: str
) -> tuple[ScoredOutput | None, str | None]:
    """One walk over the graph; returns (output, error). ``output is None``
    means the score failed — the caller stamps terminal (E-2 pattern)."""
    graph = build_scoring_graph(llm)
    state = graph.invoke(
        {
            "persona": persona or "",
            "lead_json": lead_json,
            "system_prompt": "",
            "lead_block": "",
            "raw": None,
            "output": None,
            "attempts": 0,
            "error": None,
        }
    )
    return state.get("output"), state.get("error")
