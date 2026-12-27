"""The cited passage of a document with its page and marks."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.documents.passage import build_passage
from app.auth.dependencies import get_current_principal, require_document_policy_access
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.core.logging import log_document_event
from app.db.session import get_db_session
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.documents.schemas.passages import DocumentPassageResponse
from app.models.document import Document

router = APIRouter(prefix="/documents", tags=["documents"])
_document_repository = DocumentRepository()


@router.get("/{document_id}/chunks/{chunk_id}/passage", response_model=DocumentPassageResponse)
async def get_document_passage(
    response: Response,
    document_id: str,
    chunk_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    document: Annotated[Document, Depends(require_document_policy_access(Action.view))],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    start: Annotated[
        int | None, Query(ge=0, description="Start offset of the quote in the chunk text.")
    ] = None,
    end: Annotated[
        int | None, Query(ge=0, description="End offset (exclusive) of the quote.")
    ] = None,
) -> DocumentPassageResponse:
    """The chunk text and, for a PDF, a picture of the page with the quote marked.

    ``start`` and ``end`` are the citation's ``start_offset`` and ``end_offset``. Without them,
    or when the place is not certain, nothing is marked.
    """
    del document_id
    chunk = await _document_repository.get_document_chunk_by_id(
        db_session, document_id=document.id, chunk_id=chunk_id
    )
    if chunk is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Passage not found")
    passage = await build_passage(db_session, document=document, chunk=chunk, start=start, end=end)
    response.headers["Cache-Control"] = "private, no-store"
    log_document_event(
        event="document.passage.requested",
        document_id=str(document.id),
        organization_id=principal.organization_id,
        user_id=principal.user_id,
        chunk_id=str(chunk.id),
        page_mark=passage.page_mark,
        status_code=status.HTTP_200_OK,
    )
    return passage
