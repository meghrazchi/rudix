"""Types of the question executor interface (1.8.0, R18-03).

An executor answers one evaluation question for one target and returns an
``ExecutionResult``: the answer, citations, retrieved and selected chunks, a token ledger,
timings, and a typed error (a safe code, transient or permanent, never exception text). The
run engine retries transient errors and records permanent ones on the item.

The result keeps the scored ``EvaluationQuestionComputation`` (what is persisted as the
result row) next to the typed view of it, so the existing scoring and storage do not change.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from app.workers.evaluation.question import EvaluationQuestionComputation
    from app.workers.evaluation.target import RunContext

EXECUTOR_LEGACY_RAG = "legacy_rag"
EXECUTOR_CHAT_PIPELINE = "chat_pipeline"
EXECUTOR_AGENT_TASK = "agent_task"
# ``details["pipeline"]`` of an agent task result: the worker writes it, access checks read it.
PIPELINE_AGENT = "agent"
EXECUTOR_NAMES = (EXECUTOR_LEGACY_RAG, EXECUTOR_CHAT_PIPELINE, EXECUTOR_AGENT_TASK)


class QuestionLike(Protocol):
    """What an executor reads from a question: an ORM row or a ``QuestionSnapshot``."""

    @property
    def id(self) -> UUID: ...
    @property
    def question(self) -> str: ...
    @property
    def expected_answer(self) -> str | None: ...
    @property
    def expected_document_id(self) -> UUID | None: ...
    @property
    def expected_page_number(self) -> int | None: ...
    @property
    def metadata_json(self) -> dict[str, Any] | None: ...


@dataclass(frozen=True)
class QuestionSnapshot:
    """The question as the run measures it (detached from the database session)."""

    id: UUID
    question: str
    expected_answer: str | None = None
    expected_document_id: UUID | None = None
    expected_page_number: int | None = None
    metadata_json: dict[str, Any] | None = None


def snapshot_of(question: QuestionLike) -> QuestionSnapshot:
    metadata = question.metadata_json
    return QuestionSnapshot(
        id=question.id,
        question=question.question,
        expected_answer=question.expected_answer,
        expected_document_id=question.expected_document_id,
        expected_page_number=question.expected_page_number,
        metadata_json=dict(metadata) if isinstance(metadata, dict) else None,
    )


@dataclass(frozen=True)
class ExecutionTarget:
    """Where the question is answered: one chunking target's index and its search client.

    ``db_lock`` is the lock under which the single task engine reads and writes, so a run uses
    one connection at a time; run engine v2 has none, its items hold their own short sessions."""

    label: str = ""
    index_version: str = ""
    retrieval_service: Any | None = None
    offload_blocking: bool = False
    db_lock: asyncio.Lock | None = None


@dataclass(frozen=True)
class ExecutionSettings:
    """How an item runs. Evaluation items bypass the result caches, use temperature 0, and
    ask for a seed where the provider supports one; ``trial`` shifts the seed so repeated
    trials of one item differ only by it (0-based, like ``evaluation_run_items.trial``)."""

    temperature: float = 0.0
    seed: int | None = None
    bypass_caches: bool = True
    trial: int = 0


@dataclass(frozen=True)
class ExecutorError:
    """A safe error: a short code (no exception text), and whether a retry may help."""

    code: str
    transient: bool = False
    retry_after_seconds: float | None = None


@dataclass(frozen=True)
class TokenLedger:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    llm_calls: int = 0


@dataclass(frozen=True)
class ExecutionResult:
    executor: str
    trial: int = 0
    answer: str = ""
    citations: list[dict[str, Any]] = field(default_factory=list)
    retrieved_chunks: list[dict[str, Any]] = field(default_factory=list)
    selected_chunks: list[dict[str, Any]] = field(default_factory=list)
    tokens: TokenLedger = field(default_factory=TokenLedger)
    timings_ms: dict[str, int] = field(default_factory=dict)
    error: ExecutorError | None = None
    computation: EvaluationQuestionComputation | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.computation is not None


@runtime_checkable
class QuestionExecutor(Protocol):
    """Answers one question for one target. ``execute`` never raises for a failed question:
    the failure is the result's ``error``. ``compute`` is the raw step (it raises) that the
    single task engine calls; ``execute`` wraps it with the evaluation settings."""

    name: str

    async def compute(
        self,
        ctx: RunContext,
        question: QuestionLike,
        target: ExecutionTarget,
    ) -> EvaluationQuestionComputation: ...

    async def execute(
        self,
        ctx: RunContext,
        question: QuestionLike,
        target: ExecutionTarget,
        settings: ExecutionSettings,
    ) -> ExecutionResult: ...
