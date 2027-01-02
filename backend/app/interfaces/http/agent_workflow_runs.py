"""HTTP interface of workflow runs: documents to choose from, and trying again.

Starting, reading, streaming, and cancelling a run are the routes of every agent run
(``agent_runs``); a request with a ``workflow_type`` makes it a workflow run.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.agents import run_retry, run_submission
from app.application.agents.run_access import visible_run_or_404
from app.clients import redis_client as redis_module
from app.core.logging import log_agent_event
from app.db import session as db_session_module
from app.db.session import get_db_session
from app.domains.agents.services.document_relevance import DocumentRelevanceSearch
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.documents.repositories.documents import DocumentRepository
from app.interfaces.http.agent_runs import (
    AgentRunCreateResponse,
    AgentUser,
    _feature_enabled,
    _org_and_user,
    _parse_run_id,
    _request_id_from_request,
    audit_log_service,
)
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/agent", tags=["agent-workflows"])

document_search = DocumentRelevanceSearch(
    documents=DocumentRepository(),
    retrieval=QueryRetrievalService(),
    session_factory=lambda: db_session_module.SessionLocal(),
)


# Documents whose best passage is at least this close to the best one of all are suggested, and
# always the first two. A weak match costs tokens and blurs the result; the person can add it.
SUGGESTED_SHARE = 0.8
MIN_SUGGESTED = 2


class WorkflowDocumentsRequest(BaseModel):
    question: str = Field(min_length=3, max_length=4000)
    limit: int = Field(default=10, ge=1, le=20)

    @field_validator("question")
    @classmethod
    def trimmed(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 3:
            raise ValueError("question is too short")
        return normalized


class WorkflowDocument(BaseModel):
    document_id: str
    filename: str
    file_type: str | None = None
    # Chosen for the person in advance.
    suggested: bool = False


class WorkflowDocumentsResponse(BaseModel):
    """The best match first."""

    documents: list[WorkflowDocument]


def suggested(scores: list[float]) -> list[bool]:
    """Which documents, the best match first, are chosen in advance."""
    floor = max(scores, default=0.0) * SUGGESTED_SHARE
    return [position < MIN_SUGGESTED or score >= floor for position, score in enumerate(scores)]


@router.post("/workflows/documents", response_model=WorkflowDocumentsResponse)
async def find_workflow_documents(
    payload: WorkflowDocumentsRequest,
    principal: AgentUser,
    _: Annotated[None, Depends(enforce_rate_limit(RateLimitScope.chat))],
) -> WorkflowDocumentsResponse:
    """Indexed documents that fit a task, among those the person may read and cite."""
    _feature_enabled()
    organization_id, user_id = _org_and_user(principal)
    found = await document_search.find(
        principal=principal,
        organization_id=organization_id,
        question=payload.question,
        name_query=None,
        limit=payload.limit,
    )
    log_agent_event(
        event="agent.workflow.documents_found",
        organization_id=str(organization_id),
        user_id=str(user_id),
        document_count=len(found.documents),
        embedding_tokens=found.embedding_tokens,
    )
    marks = suggested([found.scores.get(item.id, 0.0) for item in found.documents])
    return WorkflowDocumentsResponse(
        documents=[
            WorkflowDocument(
                document_id=str(item.id),
                filename=item.filename,
                file_type=item.file_type,
                suggested=mark,
            )
            for item, mark in zip(found.documents, marks, strict=True)
        ]
    )


@router.post("/runs/{run_id}/retry", response_model=AgentRunCreateResponse)
async def retry_agent_run(
    run_id: str,
    request: Request,
    principal: AgentUser,
    _: Annotated[None, Depends(enforce_rate_limit(RateLimitScope.chat))],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AgentRunCreateResponse:
    """Go on with a failed workflow run at the step that failed; finished steps are kept."""
    _feature_enabled()
    organization_id, user_id = _org_and_user(principal)
    run = await visible_run_or_404(
        db_session,
        run_id=_parse_run_id(run_id),
        organization_id=organization_id,
        principal=principal,
    )
    if not run_retry.can_retry(run, principal) or not await run_retry.queue_retry(
        db_session, run=run
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "run_not_retryable",
                "message": "This task cannot be tried again. Start a new one.",
            },
        )
    await audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        action="agent.run.retry",
        resource_type="agent_run",
        resource_id=run.id,
        request_id=_request_id_from_request(request),
        metadata={"run_id": str(run.id)},
        required=False,
    )
    await db_session.commit()
    await db_session.refresh(run)
    redis = redis_module.redis_client
    await run_retry.forget_events(redis, organization_id=organization_id, run_id=run.id)
    await run_submission.publish(db_session, run=run, redis=redis)
    return AgentRunCreateResponse(run=run_submission.queued_result(run))
