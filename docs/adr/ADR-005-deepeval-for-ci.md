# ADR-005: DeepEval eval harness in CI

- **Status**: Accepted (build plan v1.0) · 2026-12-20
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-002](ADR-002-langgraph-for-orchestration.md) · [architecture.md §8.5](../architecture.md#85-evaluation)

## Context

The intent score is produced by an LLM from a prompt. Prompts, models and providers all change.
Without a measurement, a change that makes scoring worse looks exactly like one that makes it
better, and any quality number in the README would be an opinion.

The build plan chooses DeepEval. Its documentation states that "deepeval plugs into Pytest, so
`deepeval test run` collects and runs your eval files the same way pytest would", with tests built
from `LLMTestCase` and `assert_test`
([getting started](https://deepeval.com/docs/getting-started)).

## Decision

- `packages/eval-suite/` holds a hand-labelled dataset (target 150–200 leads) and the eval tests.
- Two checks run over it: **agreement** with the human labels (Pearson correlation of predicted
  and labelled intent scores) and **regression** against a stored baseline.
- Every stored score carries the `prompt_version` and `model_version` that produced it.
- A CI workflow runs the suite when a scoring prompt or model changes and fails on regression.

## Consequences

**Positive**

- A prompt change is measured before it merges.
- Scores are reproducible: a number in the dashboard can be traced to the prompt and model that
  produced it.
- Quality claims in the README can cite a run instead of an impression.

**Negative**

- **Labelling is manual work** for one maintainer, and the labels are one person's opinion.
- **Judging costs credits.** An LLM-as-a-judge call is an LLM call; the suite must prefer plain
  statistical agreement where that is enough.
- **The sample is small.** At about 150 labelled leads, a measured correlation near 0.75 carries a
  95% interval of roughly 0.67–0.81 (Fisher-z approximation). The gate must tolerate that width.
- **The target is a target.** No correlation has been measured yet.

## Alternatives considered

| Alternative | Why not |
|---|---|
| No eval suite | Leaves quality unmeasured; the first bad prompt change ships unnoticed. |
| Hand-written evaluation scripts | Rebuilds test discovery, reporting and metrics that the library already provides. |
| Other eval tooling | Not evaluated in this phase. Worth a comparison before Phase 10 if DeepEval's dependency weight proves costly. |

## Sources (accessed 2026-12-20)

- DeepEval getting started: https://deepeval.com/docs/getting-started
- DeepEval on PyPI (current release): https://pypi.org/pypi/deepeval/json

## Revisit when

- The cost of a full run exceeds the free allowance.
- The dataset grows large enough to split into a tuning set and a held-out set.
