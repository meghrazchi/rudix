"""Which engine runs an evaluation run (R18-02).

The first delivery of a queued run decides: the flag ``evaluation_run_engine_v2`` (F159
precedence: organization override, else the environment default) and the dataset type. The
choice is written to ``config.run_engine``; every later delivery reads it. A run that already
started without the marker (a run of the previous release in flight) stays on the single task
path.
"""

from __future__ import annotations

from uuid import UUID

from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.evaluations.repositories.run_control import (
    ENGINE_KEY,
    ENGINE_V1,
    ENGINE_V2,
    RunControlRepository,
    run_engine_of,
)
from app.domains.evaluations.schemas.agent_task import DATASET_TYPE_AGENT_TASK, dataset_type_of
from app.models.enums import EvaluationRunStatus
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation import facade

FLAG_NAME = "evaluation_run_engine_v2"
_control = RunControlRepository()
_flags = FeatureFlagService()


async def select_engine(run_id: UUID) -> str:
    """``"v1"`` or ``"v2"`` for this run, recording the choice on a queued run."""
    f = facade()
    async with f.SessionLocal() as session:
        run = await f._evaluation_repository.get_evaluation_run(session, evaluation_run_id=run_id)
        if run is None:
            raise PermanentTaskError(f"Evaluation run not found: {run_id}")
        recorded = run_engine_of(run)
        if recorded in (ENGINE_V1, ENGINE_V2):
            return recorded
        if run.status != EvaluationRunStatus.queued.value:
            return ENGINE_V1
        evaluation_set = await f._evaluation_repository.get_evaluation_set_by_id(
            session, evaluation_set_id=run.evaluation_set_id
        )
        if evaluation_set is None:
            raise PermanentTaskError(f"Evaluation set not found for run: {run_id}")
        organization_id = evaluation_set.organization_id
        enabled = await _flags.is_enabled(
            session, organization_id=organization_id, flag_name=FLAG_NAME
        )
        agent_set = (
            dataset_type_of(getattr(evaluation_set, "scope_json", None)) == DATASET_TYPE_AGENT_TASK
        )
        # Agent-task datasets move to the engine with the executor interface (R18-03).
        if not enabled or agent_set:
            # No marker: absence means the single task engine, so a flag-off run is stored
            # exactly as before.
            return ENGINE_V1
        await _control.merge_config(
            session,
            organization_id=organization_id,
            run_id=run_id,
            patch={ENGINE_KEY: ENGINE_V2},
        )
        await session.commit()
        return ENGINE_V2
