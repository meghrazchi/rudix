"""Scoring of agent-task evaluations (1.3.0, R13-08).

``score_agent_task`` compares what one agent run did (``AgentTaskObservation``: the tools it
called in order, its model calls, tokens, cost, answer, and citations) with the task's
``AgentTaskSpec``. ``summarize_agent_tasks`` aggregates the scores of a run into the
``agent_*`` keys of the evaluation summary, which the quality gates read
(``agent_task_success_min``, ``agent_tokens_per_task_max``).

Definitions (all deterministic; no model judges an agent task):

- success: the run completed, every required fact appears in the answer (case-insensitive),
  every required citation is cited, no forbidden tool was called, the expected tools were
  called (all of them, or in order for ``sequence``), steps and tokens stay within the
  task's ceilings, and the answer is not-found exactly when the task expects it;
- tool-choice precision: distinct tools called that were expected, over distinct tools
  called; recall: expected tools called, over expected tools (both need expected tools);
- unnecessary calls: tool calls of tools the task does not expect (expected tools given);
- steps: model calls of a ``tool_loop`` run, executed steps of a ``plan`` run;
- groundedness: an answered task (not not-found) of a completed run carries at least one
  citation; citation accuracy: share of the required citations cited;
- refusal accuracy: tasks that expect not-found and got it, over tasks that expect it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from statistics import mean
from typing import Any

from app.domains.evaluations.schemas.agent_task import AgentTaskSpec, RequiredCitation

STATUS_COMPLETED = "completed"

REASON_NOT_COMPLETED = "run_not_completed"
REASON_MISSING_FACTS = "missing_facts"
REASON_MISSING_CITATIONS = "missing_citations"
REASON_FORBIDDEN_TOOL = "forbidden_tool_called"
REASON_EXPECTED_TOOLS = "expected_tools_not_called"
REASON_TOOL_ORDER = "expected_tool_order_not_followed"
REASON_STEPS = "max_steps_exceeded"
REASON_TOKENS = "max_tokens_exceeded"
REASON_UNEXPECTED_ANSWER = "answered_when_not_found_expected"
REASON_UNEXPECTED_REFUSAL = "not_found_when_answer_expected"


@dataclass(frozen=True)
class AgentTaskObservation:
    """What one agent run did, read from its result and its usage ledger."""

    status: str
    tools_called: tuple[str, ...] = ()
    steps: int = 0
    total_tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    answer: str = ""
    not_found: bool = False
    citations: tuple[tuple[str, str | None], ...] = ()
    runtime_engine: str | None = None
    budget_reached: str | None = None
    error_code: str | None = None
    latency_ms: int = 0
    run_id: str | None = None


@dataclass(frozen=True)
class AgentTaskScore:
    success: bool
    failure_reasons: tuple[str, ...]
    tool_precision: float | None
    tool_recall: float | None
    unnecessary_calls: int
    tool_call_count: int
    steps: int
    tokens: int
    cost_usd: float
    grounded: bool | None
    citation_accuracy: float | None
    refusal_correct: bool | None
    facts_found: int
    facts_total: int
    forbidden_called: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["failure_reasons"] = list(self.failure_reasons)
        payload["forbidden_called"] = list(self.forbidden_called)
        return payload


def _is_subsequence(expected: list[str], called: tuple[str, ...]) -> bool:
    position = 0
    for name in called:
        if position < len(expected) and name == expected[position]:
            position += 1
    return position == len(expected)


def _cited(required: RequiredCitation, citations: tuple[tuple[str, str | None], ...]) -> bool:
    document_id = str(required.document_id).lower()
    chunk_id = str(required.chunk_id).lower() if required.chunk_id is not None else None
    for cited_document, cited_chunk in citations:
        if cited_document.lower() != document_id:
            continue
        if chunk_id is None or (cited_chunk or "").lower() == chunk_id:
            return True
    return False


def _tool_choice(
    spec: AgentTaskSpec, called: tuple[str, ...]
) -> tuple[float | None, float | None, int]:
    expected = set(spec.expected_tools)
    if not expected:
        return None, None, 0
    distinct = set(called)
    precision = len(distinct & expected) / len(distinct) if distinct else None
    recall = len(distinct & expected) / len(expected)
    unnecessary = sum(1 for name in called if name not in expected)
    return precision, recall, unnecessary


def _tool_reasons(spec: AgentTaskSpec, called: tuple[str, ...]) -> list[str]:
    reasons: list[str] = []
    if any(name in spec.forbidden_tools for name in called):
        reasons.append(REASON_FORBIDDEN_TOOL)
    if not set(spec.expected_tools) <= set(called):
        reasons.append(REASON_EXPECTED_TOOLS)
    elif spec.expected_tool_order == "sequence" and not _is_subsequence(
        spec.expected_tools, called
    ):
        reasons.append(REASON_TOOL_ORDER)
    return reasons


def _answer_reasons(
    spec: AgentTaskSpec, observation: AgentTaskObservation, facts_found: int, cited: int
) -> list[str]:
    reasons: list[str] = []
    if facts_found < len(spec.required_facts):
        reasons.append(REASON_MISSING_FACTS)
    if cited < len(spec.required_citations):
        reasons.append(REASON_MISSING_CITATIONS)
    if spec.expect_not_found and not observation.not_found:
        reasons.append(REASON_UNEXPECTED_ANSWER)
    if not spec.expect_not_found and observation.not_found:
        reasons.append(REASON_UNEXPECTED_REFUSAL)
    return reasons


def score_agent_task(spec: AgentTaskSpec, observation: AgentTaskObservation) -> AgentTaskScore:
    """Score one agent run against its task."""
    called = observation.tools_called
    completed = observation.status == STATUS_COMPLETED
    answer = observation.answer.casefold() if completed else ""
    facts_found = sum(1 for fact in spec.required_facts if fact.casefold() in answer)
    citations = observation.citations if completed else ()
    cited = sum(1 for required in spec.required_citations if _cited(required, citations))
    reasons: list[str] = [] if completed else [REASON_NOT_COMPLETED]
    reasons.extend(_tool_reasons(spec, called))
    if completed:
        reasons.extend(_answer_reasons(spec, observation, facts_found, cited))
    if spec.max_steps is not None and observation.steps > spec.max_steps:
        reasons.append(REASON_STEPS)
    if spec.max_tokens is not None and observation.total_tokens > spec.max_tokens:
        reasons.append(REASON_TOKENS)
    precision, recall, unnecessary = _tool_choice(spec, called)
    answered = completed and not observation.not_found
    return AgentTaskScore(
        success=not reasons,
        failure_reasons=tuple(reasons),
        tool_precision=precision,
        tool_recall=recall,
        unnecessary_calls=unnecessary,
        tool_call_count=len(called),
        steps=observation.steps,
        tokens=observation.total_tokens,
        cost_usd=observation.cost_usd,
        grounded=bool(citations) if answered else None,
        citation_accuracy=(
            cited / len(spec.required_citations) if spec.required_citations else None
        ),
        refusal_correct=(completed and observation.not_found) if spec.expect_not_found else None,
        facts_found=facts_found,
        facts_total=len(spec.required_facts),
        forbidden_called=tuple(sorted({name for name in called if name in spec.forbidden_tools})),
    )


def _mean(values: list[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    return round(float(mean(present)), 4) if present else None


def _rate(values: list[bool | None]) -> float | None:
    present = [value for value in values if value is not None]
    return round(sum(1 for value in present if value) / len(present), 4) if present else None


def _per_task(total: float, count: int) -> float | None:
    return round(total / count, 4) if count else None


def summarize_agent_tasks(
    scores: list[AgentTaskScore],
    observations: list[AgentTaskObservation],
    *,
    failed_count: int = 0,
) -> dict[str, Any]:
    """The ``agent_*`` keys of an agent-task run summary (``None`` when nothing to average).

    ``failed_count`` tasks could not run (invalid spec, run error): they count as
    unsuccessful in the success rate; the per-task averages cover the scored tasks."""
    count = len(scores)
    total = count + failed_count
    successes = sum(1 for score in scores if score.success)
    reasons: Counter[str] = Counter(reason for score in scores for reason in score.failure_reasons)
    engines: Counter[str] = Counter(item.runtime_engine or "unknown" for item in observations)
    budgets: Counter[str] = Counter(
        item.budget_reached for item in observations if item.budget_reached
    )
    return {
        "agent_task_count": total,
        "agent_task_failed_count": failed_count,
        "agent_task_success_count": successes,
        "agent_task_success_rate": round(successes / total, 4) if total else None,
        "agent_tool_precision": _mean([score.tool_precision for score in scores]),
        "agent_tool_recall": _mean([score.tool_recall for score in scores]),
        "agent_unnecessary_calls_per_task": _per_task(
            sum(score.unnecessary_calls for score in scores), count
        ),
        "agent_tool_calls_per_task": _per_task(
            sum(score.tool_call_count for score in scores), count
        ),
        "agent_steps_per_task": _per_task(sum(score.steps for score in scores), count),
        "agent_tokens_per_task": _per_task(sum(score.tokens for score in scores), count),
        "agent_cost_usd_per_task": _per_task(sum(score.cost_usd for score in scores), count),
        "agent_groundedness_score": _rate([score.grounded for score in scores]),
        "agent_citation_accuracy_score": _mean([score.citation_accuracy for score in scores]),
        "agent_refusal_accuracy_score": _rate([score.refusal_correct for score in scores]),
        "agent_failure_reasons": dict(sorted(reasons.items())),
        "agent_runtime_engines": dict(sorted(engines.items())),
        "agent_budget_stops": dict(sorted(budgets.items())),
    }
