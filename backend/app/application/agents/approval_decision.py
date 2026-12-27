"""What a decision on an approval does to the run that waits for it.

- approved: the run goes back to ``queued`` and ``agents.run.resume`` continues it, whether
  it was submitted inline or in worker mode (``AGENT_RUN_EXECUTION``). A run that nothing can
  continue (paused before its request was stored, or an approval that names no tool) fails
  with ``run_not_resumable`` instead of looking active for ever;
- rejected: the run fails with the reason;
- changes requested: the run keeps waiting.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.agents import run_submission
from app.domains.agents.repositories import AgentRunRepository
from app.models.agent import AgentApproval, AgentRun
from app.models.enums import AgentApprovalStatus, AgentRunStatus

RUN_NOT_RESUMABLE = "run_not_resumable"

_repository = AgentRunRepository()


async def apply_decision(
    session: AsyncSession, *, run: AgentRun, approval: AgentApproval, reason: str | None
) -> bool:
    """Move a waiting run on after its approval was decided; True when a task resumes it."""
    if run.status != AgentRunStatus.waiting_approval.value:
        return False
    if approval.status == AgentApprovalStatus.approved.value:
        if run_submission.can_resume(run, approval):
            await run_submission.queue_resume(session, run=run, approval_id=approval.id)
            return True
        await _repository.update_agent_run(
            session,
            agent_run_id=run.id,
            organization_id=run.organization_id,
            status=AgentRunStatus.failed.value,
            completed_at=datetime.now(tz=UTC),
            error_message="This run cannot continue after the approval. Start it again.",
            error_details={"code": RUN_NOT_RESUMABLE, "details": {}},
        )
    elif approval.status == AgentApprovalStatus.rejected.value:
        await _repository.update_agent_run(
            session,
            agent_run_id=run.id,
            organization_id=run.organization_id,
            status=AgentRunStatus.failed.value,
            error_message=f"Approval rejected: {reason}"
            if reason
            else "Approval request rejected.",
        )
    return False
