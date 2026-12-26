"""The targets of a run on the engine (R18-02, R18-03).

A question-answer run has the chunking comparison targets of its config. An agent-task run
has one target without an index: tasks run through the agent loop, not through retrieval.
"""

from __future__ import annotations

from app.domains.evaluations.schemas.agent_task import DATASET_TYPE_AGENT_TASK
from app.workers.evaluation.agent_task import AGENT_TASK_LABEL
from app.workers.evaluation.config import ChunkingComparisonTarget, resolve_comparison_targets
from app.workers.evaluation.target import RunContext

AGENT_PROFILE_SOURCE = "agent_task"


def is_agent_run(ctx: RunContext) -> bool:
    return ctx.dataset_type == DATASET_TYPE_AGENT_TASK


def run_targets(ctx: RunContext) -> list[ChunkingComparisonTarget]:
    if is_agent_run(ctx):
        return [
            ChunkingComparisonTarget(
                label=AGENT_TASK_LABEL,
                profile_source=AGENT_PROFILE_SOURCE,
                chunking_profile_id=None,
                chunking_profile_config=None,
                chunking_strategy=None,
                profile_version=None,
            )
        ]
    return resolve_comparison_targets(ctx.run_config)
