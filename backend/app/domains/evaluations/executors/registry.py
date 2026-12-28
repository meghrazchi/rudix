"""Which executor answers a question, and how an item is set up (R18-03).

The concrete executors are imported on first use: they depend on the evaluation worker
modules, which import this package.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.config import settings
from app.domains.evaluations.executors.types import (
    EXECUTOR_AGENT_TASK,
    EXECUTOR_CHAT_PIPELINE,
    EXECUTOR_LEGACY_RAG,
    ExecutionSettings,
    QuestionExecutor,
)
from app.domains.evaluations.schemas.agent_task import DATASET_TYPE_AGENT_TASK
from app.workers.evaluation_index_cleanup import is_eval_index_version

if TYPE_CHECKING:
    from app.workers.evaluation.target import RunContext


def run_executor_name(ctx: RunContext) -> str:
    """The executor a run is recorded with (``evaluation_runs.executor``)."""
    if ctx.dataset_type == DATASET_TYPE_AGENT_TASK:
        return EXECUTOR_AGENT_TASK
    if ctx.pipeline_principal is not None:
        return EXECUTOR_CHAT_PIPELINE
    return EXECUTOR_LEGACY_RAG


def item_executor_name(ctx: RunContext, index_version: str) -> str:
    """The executor of one item: a re-ingested comparison target (an ``eval-`` index
    version) keeps ``legacy_rag`` because the chat pipeline reads the live index only."""
    name = run_executor_name(ctx)
    if name == EXECUTOR_CHAT_PIPELINE and is_eval_index_version(index_version):
        return EXECUTOR_LEGACY_RAG
    return name


def get_executor(name: str) -> QuestionExecutor:
    if name == EXECUTOR_AGENT_TASK:
        from app.domains.evaluations.executors.agent_task import AgentTaskExecutor

        return AgentTaskExecutor()
    if name == EXECUTOR_CHAT_PIPELINE:
        from app.domains.evaluations.executors.chat_pipeline import ChatPipelineExecutor

        return ChatPipelineExecutor()
    if name == EXECUTOR_LEGACY_RAG:
        from app.domains.evaluations.executors.legacy_rag import LegacyRagExecutor

        return LegacyRagExecutor()
    raise ValueError(f"Unknown evaluation executor: {name}")


def executor_for(ctx: RunContext, index_version: str) -> QuestionExecutor:
    return get_executor(item_executor_name(ctx, index_version))


def settings_for_item(ctx: RunContext, *, trial: int) -> ExecutionSettings:
    """Cold caches (unless the run asks for ``warm``, R12-11), temperature 0, and a seed that
    changes with the trial so repeated trials are comparable draws of the same item."""
    return ExecutionSettings(
        temperature=0.0,
        seed=settings.evaluation_seed + trial,
        bypass_caches=ctx.run_config.cache_mode != "warm",
        trial=trial,
    )
