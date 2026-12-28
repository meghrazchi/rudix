"""Question executors of evaluation runs (1.8.0, R18-03).

``QuestionExecutor`` is the one interface a run uses to answer a question: ``legacy_rag``
(the evaluation worker's own pipeline), ``chat_pipeline`` (``ChatPipeline``, R12-11) and
``agent_task`` (the agent loop, R13-08).
"""

from app.domains.evaluations.executors.registry import (
    executor_for,
    get_executor,
    item_executor_name,
    run_executor_name,
    settings_for_item,
)
from app.domains.evaluations.executors.types import (
    EXECUTOR_AGENT_TASK,
    EXECUTOR_CHAT_PIPELINE,
    EXECUTOR_LEGACY_RAG,
    EXECUTOR_NAMES,
    ExecutionResult,
    ExecutionSettings,
    ExecutionTarget,
    ExecutorError,
    QuestionExecutor,
    QuestionLike,
    QuestionSnapshot,
    TokenLedger,
    snapshot_of,
)

__all__ = [
    "EXECUTOR_AGENT_TASK",
    "EXECUTOR_CHAT_PIPELINE",
    "EXECUTOR_LEGACY_RAG",
    "EXECUTOR_NAMES",
    "ExecutionResult",
    "ExecutionSettings",
    "ExecutionTarget",
    "ExecutorError",
    "QuestionExecutor",
    "QuestionLike",
    "QuestionSnapshot",
    "TokenLedger",
    "executor_for",
    "get_executor",
    "item_executor_name",
    "run_executor_name",
    "settings_for_item",
    "snapshot_of",
]
